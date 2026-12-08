"""Fetch a skill from a URL: a GitHub repository, folder or file, or a direct ``.zip`` / ``.skill`` link.

Everything fetched is untrusted. Each request, and each redirect hop, goes through the
outbound URL guard that protects MCP server URLs (``services.url_guard``: public ``https``
hosts only, no credentials, no private or metadata addresses). Redirects are followed by hand,
at most ``MAX_REDIRECTS`` of them, so no hop can reach a host the guard has not seen. Every
request has a timeout and a byte cap (``spec.MAX_UPLOAD_BYTES``, 10 MB) that is counted on the
bytes actually received, not on ``Content-Length``.

GitHub: the ref (a branch, tag or the default branch) is resolved to a commit SHA with the
unauthenticated REST API, and the codeload archive of THAT SHA is downloaded, so what the user
reviews is exactly what a later "check for update" can compare against. The skill folder is
the given path, or the only folder in the repository with a ``SKILL.md``; with several,
``MultipleSkills`` lists them. The result is a ``SkillPackage`` with source ``url`` and
``source_ref`` = the canonical URL + ``@<sha>``; it goes through the same review as an upload.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple
from urllib.parse import quote, unquote, urljoin, urlparse

import httpx

from . import spec
from .spec import MultipleSkills, SkillError, SkillPackage

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 4
API_MAX_BYTES = 256 * 1024
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
GITHUB_HOSTS = ("github.com", "www.github.com")
_NAME_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_USER_AGENT = "sparky-skill-import"

ClientFactory = Callable[[], httpx.AsyncClient]


class FetchError(SkillError):
    """The URL could not be fetched; the message is shown to the user."""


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


async def fetch_bytes(
    url: str,
    *,
    max_bytes: int = spec.MAX_UPLOAD_BYTES,
    headers: Optional[dict] = None,
    client_factory: Optional[ClientFactory] = None,
) -> Tuple[int, bytes]:
    """GET ``url`` through the URL guard; ``(status, body)``. Redirects are re-validated
    hop by hop; a body over ``max_bytes`` is refused as soon as it is seen."""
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
                        raise FetchError(_too_big(max_bytes))
                    chunks: List[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise FetchError(_too_big(max_bytes))
                        chunks.append(chunk)
                    return resp.status_code, b"".join(chunks)
            except FetchError:
                raise
            except httpx.TimeoutException:
                raise FetchError("The server took too long to answer") from None
            except httpx.HTTPError as exc:
                logger.info("Skill fetch failed for %s: %s", _label(current), type(exc).__name__)
                raise FetchError("Could not download the URL") from None
        raise FetchError("The URL redirects too many times")


def _too_big(limit: int) -> str:
    return f"The download is larger than {limit // (1024 * 1024)} MB" if limit >= 1024 * 1024 else "The server's answer is too large"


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


async def _resolve_commit(
    gh: GithubRef, client_factory: Optional[ClientFactory]
) -> Tuple[str, str, str]:
    """``(sha, ref, path)``: the commit the URL points at, the ref and the folder inside it."""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    segs = gh.ref_and_path
    candidates = [(i, "/".join(segs[:i])) for i in range(1, min(len(segs), 4) + 1)] if segs else [(0, "HEAD")]
    last_status = 404
    for taken, ref in candidates:
        api = f"https://api.github.com/repos/{quote(gh.owner)}/{quote(gh.repo)}/commits/{quote(ref, safe='/')}"
        status, body = await fetch_bytes(api, max_bytes=API_MAX_BYTES, headers=headers, client_factory=client_factory)
        last_status = status
        if status == 200:
            try:
                sha = str(json.loads(body.decode("utf-8")).get("sha", ""))
            except (ValueError, AttributeError):
                sha = ""
            if not _SHA.match(sha):
                raise FetchError("GitHub's answer could not be read")
            path = "/".join(segs[taken:])
            if gh.kind == "blob":
                path = path.rsplit("/", 1)[0] if "/" in path else ""
            return sha, ref, path
        if status in (403, 429):
            raise FetchError("GitHub is limiting requests right now; try again in a few minutes")
        if status not in (404, 422):
            raise FetchError(f"GitHub answered with an error ({status})")
    if last_status in (404, 422):
        raise FetchError("GitHub could not find that repository or branch (private repositories are not supported)")
    raise FetchError("Could not read the GitHub repository")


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
        sha, ref, in_repo = await _resolve_commit(gh, client_factory)
        subdir = (path or "").strip("/") or in_repo
        archive = f"https://codeload.github.com/{quote(gh.owner)}/{quote(gh.repo)}/zip/{sha}"
        status, data = await fetch_bytes(archive, client_factory=client_factory)
        if status != 200:
            raise FetchError(f"GitHub could not provide the archive ({status})")
        pkg = spec.package_from_zip(
            data, select=True, strip_wrapper=True, subdir=subdir or None,
            source_ref=canonical_source(gh, ref, subdir, sha),
        )
        chosen = subdir or ""
        pkg.pinned_url = f"https://github.com/{gh.owner}/{gh.repo}/tree/{sha}" + (f"/{chosen}" if chosen else "")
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
