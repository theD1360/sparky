"""Fetch a skill from a URL: a GitHub repository, folder or file, or a direct ``.zip`` / ``.skill`` link.

Everything fetched is untrusted. Each request, and each redirect hop, goes through the
outbound URL guard that protects MCP server URLs (``services.url_guard``: public ``https``
hosts only, no credentials, no private or metadata addresses). Redirects are followed by hand,
at most ``MAX_REDIRECTS`` of them, so no hop can reach a host the guard has not seen. Every
request has a timeout and a byte cap (``spec.MAX_UPLOAD_BYTES``, 10 MB) that is counted on the
bytes actually received, not on ``Content-Length``.

GitHub: the ref (a branch, tag or the default branch) is resolved to a commit SHA with the
unauthenticated REST API. The repository is NOT downloaded: the commit's file tree is listed
(``git/trees/<sha>?recursive=1``), the skill folder is chosen from it (the given path, or the
only folder with a ``SKILL.md``; with several, ``MultipleSkills`` lists up to 50 of them without
fetching any file), the sizes and kinds are checked against the skill limits, and only that
folder's files are fetched from ``raw.githubusercontent.com`` at that SHA. When the tree is too
big or truncated, the folder is listed with the contents API instead (a folder link is then
required). The files go through the same validation as an upload (``spec.finish_package``). The
result is a ``SkillPackage`` with source ``url`` and ``source_ref`` = the canonical URL +
``@<sha>``; it goes through the same review as an upload.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urljoin, urlparse

import httpx

from . import spec
from .spec import MultipleSkills, SkillError, SkillPackage

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 4
API_MAX_BYTES = 256 * 1024
TREE_MAX_BYTES = spec.MAX_UPLOAD_BYTES
MAX_CANDIDATES = 50
MAX_LIST_REQUESTS = 40
DOWNLOAD_PARALLEL = 8
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
GITHUB_HOSTS = ("github.com", "www.github.com")
_NAME_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_USER_AGENT = "sparky-skill-import"

ClientFactory = Callable[[], httpx.AsyncClient]


class FetchError(SkillError):
    """The URL could not be fetched; the message is shown to the user."""


class TooLarge(FetchError):
    """A response was over the byte cap."""


class RateLimited(FetchError):
    """GitHub's unauthenticated rate limit was reached."""


RATE_MESSAGE = "GitHub's rate limit for unauthenticated requests was reached; try again later"
FOLDER_HINT = "link a single skill folder, like https://github.com/<owner>/<repo>/tree/<branch>/<folder>"


@dataclass
class GithubRef:
    owner: str
    repo: str
    ref_and_path: List[str]  # path segments after /tree/ or /blob/ (empty: the default branch)
    kind: str  # "repo", "tree" or "blob"


def _default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(follow_redirects=False, timeout=TIMEOUT, headers={"User-Agent": _USER_AGENT})


async def _guard(url: str) -> str:
    from services.url_guard import avalidate_outbound_url

    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise FetchError("Only https URLs can be imported")
    try:
        return await avalidate_outbound_url(url)
    except ValueError as exc:
        raise FetchError(str(exc)) from None


async def fetch_bytes(url: str, **kw: Any) -> Tuple[int, bytes]:
    """``(status, body)`` of :func:`fetch_response`."""
    status, body, _headers = await fetch_response(url, **kw)
    return status, body


async def fetch_response(
    url: str,
    *,
    max_bytes: int = spec.MAX_UPLOAD_BYTES,
    headers: Optional[dict] = None,
    client_factory: Optional[ClientFactory] = None,
) -> Tuple[int, bytes, Any]:
    """GET ``url`` through the URL guard; ``(status, body, response headers)``. Redirects are
    re-validated hop by hop; a body over ``max_bytes`` is refused as soon as it is seen."""
    factory = client_factory or _default_client
    current = url
    async with factory() as client:
        for _hop in range(MAX_REDIRECTS + 1):
            current = await _guard(current)
            try:
                async with client.stream("GET", current, headers=headers or {}) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError("The server sent a redirect without a location")
                        current = urljoin(current, location)
                        continue
                    declared = resp.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise TooLarge(_too_big(max_bytes))
                    chunks: List[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise TooLarge(_too_big(max_bytes))
                        chunks.append(chunk)
                    return resp.status_code, b"".join(chunks), resp.headers
            except FetchError:
                raise
            except httpx.TimeoutException:
                raise FetchError("The server took too long to answer") from None
            except httpx.HTTPError as exc:
                logger.info("Skill fetch failed for %s: %s", _label(current), type(exc).__name__)
                raise FetchError("Could not download the URL") from None
        raise FetchError("The URL redirects too many times")


def _too_big(limit: int) -> str:
    if limit >= 1024 * 1024:
        return f"The download is larger than {limit // (1024 * 1024)} MB"
    return "The server's answer is too large"


def _label(url: str) -> str:
    from services.url_guard import safe_url_label

    return safe_url_label(url)


# -- reading a URL ----------------------------------------------------------------------


def parse_github_url(url: str) -> Optional[GithubRef]:
    """``github.com/<owner>/<repo>[/tree|blob/<ref>/<path>]``, or None for any other URL."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if (parsed.hostname or "").lower() not in GITHUB_HOSTS:
        return None
    segs = [unquote(p) for p in parsed.path.split("/") if p]
    if len(segs) < 2:
        raise FetchError("Use a GitHub URL like https://github.com/owner/repo")
    owner, repo = segs[0], segs[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not _NAME_PART.match(owner) or not _NAME_PART.match(repo) or repo in (".", ".."):
        raise FetchError("This is not a valid GitHub repository URL")
    if len(segs) == 2:
        return GithubRef(owner, repo, [], "repo")
    if segs[2] in ("tree", "blob") and len(segs) >= 4:
        return GithubRef(owner, repo, segs[3:], segs[2])
    raise FetchError("Use a link to the repository, or to a folder (…/tree/<branch>/<folder>) in it")


def _is_zip_url(url: str) -> bool:
    try:
        path = urlparse(url.strip()).path.lower()
    except ValueError:
        return False
    return path.endswith((".zip", ".skill"))


_GH_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
_GH_SHA_ACCEPT = "application/vnd.github.sha"


def _check_rate(status: int, headers: Any) -> None:
    """Raise ``RateLimited`` (or a clear access error) for a 403 / 429 from the GitHub API."""
    if status not in (403, 429):
        return
    if status == 429 or headers.get("x-ratelimit-remaining") == "0" or headers.get("retry-after"):
        raise RateLimited(RATE_MESSAGE)
    raise FetchError("GitHub refused the request (a private repository, or the rate limit); try again later")


async def _gh_get(
    url: str, factory: Optional[ClientFactory], max_bytes: int = API_MAX_BYTES, accept: Optional[str] = None
) -> Tuple[int, bytes]:
    headers_out = dict(_GH_HEADERS, Accept=accept) if accept else _GH_HEADERS
    status, body, headers = await fetch_response(url, max_bytes=max_bytes, headers=headers_out, client_factory=factory)
    _check_rate(status, headers)
    return status, body


def _json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise FetchError("GitHub's answer could not be read") from None


async def _resolve_commit(gh: GithubRef, client_factory: Optional[ClientFactory]) -> Tuple[str, str, str]:
    """``(sha, ref, path)``: the commit the URL points at, the ref and the folder inside it."""
    segs = gh.ref_and_path
    candidates = [(i, "/".join(segs[:i])) for i in range(1, min(len(segs), 4) + 1)] if segs else [(0, "HEAD")]
    last_status = 404
    for taken, ref in candidates:
        api = f"https://api.github.com/repos/{quote(gh.owner)}/{quote(gh.repo)}/commits/{quote(ref, safe='/')}"
        # Ask for the bare SHA: the full commit JSON carries every file's diff and can run to
        # hundreds of KB for a large commit.
        status, body = await _gh_get(api, client_factory, accept=_GH_SHA_ACCEPT)
        last_status = status
        if status == 200:
            text = body.decode("utf-8", "replace").strip()
            if _SHA.match(text):
                sha = text
            else:  # a JSON commit (servers that ignore the media type)
                data = _json(body)
                sha = str(data.get("sha", "")) if isinstance(data, dict) else ""
            if not _SHA.match(sha):
                raise FetchError("GitHub's answer could not be read")
            path = "/".join(segs[taken:])
            if gh.kind == "blob":
                path = path.rsplit("/", 1)[0] if "/" in path else ""
            return sha, ref, path
        if status not in (404, 422):
            raise FetchError(f"GitHub answered with an error ({status})")
    if last_status in (404, 422):
        raise FetchError("GitHub could not find that repository or branch (private repositories are not supported)")
    raise FetchError("Could not read the GitHub repository")


@dataclass
class Entry:
    path: str
    size: int
    kind: str  # "file", "symlink" or "submodule"


async def _list_tree(gh: GithubRef, sha: str, factory: Optional[ClientFactory]) -> Optional[List[Entry]]:
    """Every file of the commit, or None when GitHub cannot give the whole tree (too big, truncated)."""
    url = f"https://api.github.com/repos/{quote(gh.owner)}/{quote(gh.repo)}/git/trees/{sha}?recursive=1"
    try:
        status, body = await _gh_get(url, factory, TREE_MAX_BYTES)
    except TooLarge:
        return None
    if status != 200:
        raise FetchError(f"GitHub could not list the repository ({status})")
    data = _json(body)
    if not isinstance(data, dict) or data.get("truncated"):
        return None
    out: List[Entry] = []
    for item in data.get("tree") or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        kind, mode = item.get("type"), str(item.get("mode", ""))
        if kind == "commit":
            out.append(Entry(item["path"], 0, "submodule"))
        elif kind == "blob":
            out.append(Entry(item["path"], int(item.get("size") or 0), "symlink" if mode == "120000" else "file"))
    return out


async def _list_contents(gh: GithubRef, sha: str, folder: str, factory: Optional[ClientFactory]) -> List[Entry]:
    """The files under ``folder`` through the contents API (recursive, a bounded number of requests)."""
    if not folder:
        raise FetchError(f"This repository is too large to list whole; {FOLDER_HINT}")
    out: List[Entry] = []
    pending = [folder]
    requests = 0
    while pending:
        current = pending.pop()
        requests += 1
        if requests > MAX_LIST_REQUESTS or len(out) > spec.MAX_FILES + 50:
            raise FetchError(f"The folder holds too many files to import; {FOLDER_HINT}")
        url = (
            f"https://api.github.com/repos/{quote(gh.owner)}/{quote(gh.repo)}/contents/"
            f"{quote(current, safe='/')}?ref={sha}"
        )
        status, body = await _gh_get(url, factory)
        if status == 404:
            raise FetchError(f"There is no folder {current} in that repository")
        if status != 200:
            raise FetchError(f"GitHub could not list the folder ({status})")
        items = _json(body)
        if not isinstance(items, list):
            raise FetchError(f"{current} is a file, not a skill folder")
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            kind = item.get("type")
            if kind == "dir":
                pending.append(item["path"])
            elif kind == "file":
                out.append(Entry(item["path"], int(item.get("size") or 0), "file"))
            elif kind == "symlink":
                out.append(Entry(item["path"], 0, "symlink"))
            elif kind == "submodule":
                out.append(Entry(item["path"], 0, "submodule"))
    return out


def _choose_folder(entries: List[Entry], subdir: str) -> str:
    """The skill folder (``""`` = the repository root); ``MultipleSkills`` when it is ambiguous."""
    found = sorted(
        {
            e.path[: -len(spec.SKILL_FILE)].rstrip("/")
            for e in entries
            if e.kind == "file" and (e.path == spec.SKILL_FILE or e.path.endswith("/" + spec.SKILL_FILE))
        }
    )
    wanted = subdir.strip("/")
    if wanted:
        try:
            wanted = spec.clean_path(wanted)
        except SkillError:
            raise SkillError("The path to the skill folder is not valid") from None
        under = [c for c in found if c == wanted or c.startswith(wanted + "/")]
        if not under:
            raise SkillError(f"There is no SKILL.md in {wanted}")
        if wanted in under:
            return wanted
        found = under
    if not found:
        raise SkillError("The repository has no SKILL.md")
    if len(found) > 1:
        raise MultipleSkills(found[:MAX_CANDIDATES], total=len(found))
    return found[0]


async def _download_folder(
    gh: GithubRef, sha: str, folder: str, entries: List[Entry], factory: Optional[ClientFactory]
) -> Dict[str, bytes]:
    """The files of ``folder`` (path relative to it -> bytes). The skill limits are checked on the
    tree's own sizes and kinds BEFORE any file is downloaded."""
    prefix = folder + "/" if folder else ""
    chosen = []
    for e in entries:
        if not e.path.startswith(prefix):
            continue
        rel = e.path[len(prefix):]
        if rel.split("/")[-1] in spec._IGNORED_NAMES:
            continue
        if e.kind == "symlink":
            raise SkillError(f"The skill contains a symbolic link: {e.path!r}")
        if e.kind == "submodule":
            raise SkillError(f"The skill contains a Git submodule: {e.path!r}")
        chosen.append((rel, e))
    if not chosen:
        raise SkillError("The skill folder is empty")
    if len(chosen) > spec.MAX_FILES + 50:
        raise SkillError(f"The skill has more than {spec.MAX_FILES} files")
    total = 0
    for rel, e in chosen:
        if e.size > spec.MAX_FILE_BYTES:
            raise SkillError(f"{rel} is larger than {spec.MAX_FILE_BYTES // 1024} KB")
        total += e.size
    if total > spec.MAX_TOTAL_BYTES:
        raise SkillError(f"The skill folder is larger than {spec.MAX_TOTAL_BYTES // (1024 * 1024)} MB")

    sem = asyncio.Semaphore(DOWNLOAD_PARALLEL)

    async def get(rel: str, e: Entry) -> Tuple[str, bytes]:
        url = f"https://raw.githubusercontent.com/{quote(gh.owner)}/{quote(gh.repo)}/{sha}/{quote(e.path, safe='/')}"
        async with sem:
            status, data = await fetch_bytes(url, max_bytes=spec.MAX_FILE_BYTES, client_factory=factory)
        if status != 200:
            raise FetchError(f"GitHub could not provide {rel} ({status})")
        return rel, data

    return dict(await asyncio.gather(*(get(rel, e) for rel, e in chosen)))


async def _import_github(gh: GithubRef, path: Optional[str], factory: Optional[ClientFactory]) -> SkillPackage:
    sha, ref, in_repo = await _resolve_commit(gh, factory)
    subdir = (path or "").strip("/") or in_repo
    entries = await _list_tree(gh, sha, factory)
    if entries is None:  # too big or truncated: list just the folder that was asked for
        entries = await _list_contents(gh, sha, subdir, factory)
    folder = _choose_folder(entries, subdir)
    files = await _download_folder(gh, sha, folder, entries, factory)
    pkg = spec.finish_package(
        files,
        folder=folder.rsplit("/", 1)[-1] if folder else None,
        source="upload",
        source_ref=canonical_source(gh, ref, subdir, sha),
    )
    pkg.pinned_url = f"https://github.com/{gh.owner}/{gh.repo}/tree/{sha}" + (f"/{subdir}" if subdir else "")
    return pkg


def canonical_source(gh: GithubRef, ref: str, path: str, sha: str) -> str:
    """The URL that names this skill (the ref it came from, not the commit) plus ``@<sha>``."""
    base = f"https://github.com/{gh.owner}/{gh.repo}"
    if ref == sha:
        ref = "HEAD" if path else ""  # a pinned commit: re-checking follows the default branch
    elif ref == "HEAD" and not path:
        ref = ""
    if ref:
        base += f"/tree/{ref}" + (f"/{path}" if path else "")
    return f"{base}@{sha}"


async def import_from_url(
    url: str,
    *,
    path: Optional[str] = None,
    client_factory: Optional[ClientFactory] = None,
) -> SkillPackage:
    """Download and validate one skill from ``url`` (see the module docstring).

    ``path`` picks the skill folder inside the archive (after a ``MultipleSkills``). Raises
    ``SkillError`` (``FetchError``, ``MultipleSkills``) with a message fit for the user.
    """
    url = (url or "").strip()
    if not url or len(url) > 2000:
        raise SkillError("Enter the URL of a GitHub repository or a .zip / .skill file")
    gh = parse_github_url(url)
    if gh is not None:
        pkg = await _import_github(gh, path, client_factory)
    elif _is_zip_url(url):
        status, data = await fetch_bytes(url, client_factory=client_factory)
        if status != 200:
            raise FetchError(f"The server answered with an error ({status})")
        clean = urlparse(url)._replace(fragment="").geturl()
        digest = hashlib.sha256(data).hexdigest()[:12]
        pkg = spec.package_from_zip(
            data, select=True, subdir=(path or "").strip("/") or None, source_ref=f"{clean}@sha256:{digest}"
        )
        pkg.pinned_url = clean
    else:
        raise SkillError("Use a GitHub repository or folder URL, or a direct link to a .zip or .skill file")
    pkg.source = "url"
    return pkg


__all__ = ["FetchError", "MultipleSkills", "import_from_url", "parse_github_url", "fetch_bytes", "canonical_source"]
