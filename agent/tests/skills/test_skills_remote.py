"""Import from a URL: GitHub and direct archives, with the HTTP layer mocked (no network).

The outbound URL guard is replaced by a fake that records every URL it is asked about and
refuses a few hosts, so the tests can check that EVERY request and every redirect hop is guarded.
"""

from __future__ import annotations

import io
import json
import stat
import zipfile
from types import SimpleNamespace
from typing import Callable, Dict, List

import httpx
import pytest
from conftest import skill_md
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user
from servers.chat import app
from servers.chat.routes import skills as routes
from sparky.skills import remote, spec
from sparky.skills.remote import FetchError

SHA = "a" * 40
BAD_HOSTS = {"evil.internal", "127.0.0.1", "169.254.169.254", "localhost"}


def zip_of(entries: Dict[str, bytes], symlinks=()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, data in entries.items():
            info = zipfile.ZipInfo(path)
            mode = stat.S_IFLNK | 0o777 if path in symlinks else stat.S_IFREG | 0o644
            info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


@pytest.fixture
def guarded(monkeypatch) -> List[str]:
    """Replace the URL guard's check; returns the list of URLs it was asked about."""
    asked: List[str] = []

    async def fake(url: str) -> str:
        from urllib.parse import urlparse

        asked.append(url)
        if urlparse(url).hostname in BAD_HOSTS:
            raise ValueError("URL is not allowed: the host must be a publicly reachable http(s) address")
        return url

    monkeypatch.setattr("services.url_guard.avalidate_outbound_url", fake)
    return asked


def factory(handler: Callable[[httpx.Request], httpx.Response]):
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def github(files: Dict[str, bytes], *, refs: Dict[str, int] = None, seen: List[str] = None, tree=None, modes=None,
           sizes=None, contents_ok=True, rate=None):
    """A fake GitHub (no archive download exists any more): commits API, git trees API, contents API
    and raw.githubusercontent.com. ``files`` is path -> bytes at the commit; ``tree`` overrides the
    tree answer (e.g. ``{"truncated": True, "tree": []}``); ``modes`` / ``sizes`` override one path."""
    modes, sizes = modes or {}, sizes or {}

    def entries():
        return [
            {"path": p, "mode": modes.get(p, "100644"), "type": "commit" if modes.get(p) == "160000" else "blob",
             "size": sizes.get(p, len(c)), "sha": "x"}
            for p, c in files.items()
        ]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        host = request.url.host
        if host == "api.github.com" and rate:
            return httpx.Response(rate[0], headers=rate[1], json={"message": "rate limit"})
        if host == "api.github.com" and "/commits/" in url:
            ref = url.split("/commits/", 1)[1]
            status = (refs or {}).get(ref, 200)
            if status != 200:
                return httpx.Response(status, json={"message": "nope"})
            if request.headers.get("accept") == "application/vnd.github.sha":
                return httpx.Response(200, text=SHA)
            # like the real API: the full commit carries every file's diff, often past the cap
            return httpx.Response(200, json={"sha": SHA, "files": [{"patch": "x" * 400_000}]})
        if host == "api.github.com" and "/git/trees/" in url:
            assert url.split("/git/trees/")[1] == SHA + "?recursive=1"
            return httpx.Response(200, json=tree if tree is not None else {"truncated": False, "tree": entries()})
        if host == "api.github.com" and "/contents/" in url:
            assert contents_ok
            folder = url.split("/contents/", 1)[1].split("?")[0].strip("/")
            items = []
            subdirs = set()
            for p, c in files.items():
                if p.startswith(folder + "/"):
                    rest = p[len(folder) + 1:]
                    if "/" in rest:
                        subdirs.add(folder + "/" + rest.split("/")[0])
                    else:
                        items.append({"path": p, "type": "symlink" if modes.get(p) == "120000" else "file", "size": sizes.get(p, len(c))})
            items += [{"path": d, "type": "dir", "size": 0} for d in sorted(subdirs)]
            return httpx.Response(200, json=items)
        if host == "raw.githubusercontent.com":
            prefix = f"/acme/tools/{SHA}/"
            assert request.url.path.startswith(prefix)
            path = request.url.path[len(prefix):]
            return httpx.Response(200, content=files[path]) if path in files else httpx.Response(404)
        return httpx.Response(404)

    return factory(handler)


# a repository bigger than any download cap would allow: only the tree and one folder are ever fetched
REPO = {
    "README.md": b"# repo",
    "skills/pdf/SKILL.md": skill_md("pdf", "Fill PDFs. Use for PDFs."),
    "skills/pdf/ref/guide.md": b"# guide",
    "docs/big.bin": b"\x00" * (2 * 1024 * 1024),
    "link": b"/etc/passwd",
}
BIG = {"docs/huge.bin": b"x"}
BIG_SIZES = {"docs/huge.bin": 50 * 1024 * 1024}


def raw_requests(seen: List[str]) -> List[str]:
    return [u for u in seen if "raw.githubusercontent.com" in u]


# -- GitHub ------------------------------------------------------------------------------------


async def test_github_repo_url_uses_the_tree_and_downloads_only_the_skill_folder(guarded):
    seen: List[str] = []
    files = {**REPO, **{"big/%d.bin" % i: b"x" for i in range(3)}}
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools",
        client_factory=github(files, sizes={"docs/big.bin": 400 * 1024 * 1024}, modes={"link": "120000"}, seen=seen),
    )
    assert pkg.name == "pdf" and pkg.source == "url"
    assert sorted(pkg.files) == ["SKILL.md", "ref/guide.md"]
    assert pkg.source_ref == f"https://github.com/acme/tools@{SHA}"
    assert pkg.pinned_url == f"https://github.com/acme/tools/tree/{SHA}"
    assert seen[0] == "https://api.github.com/repos/acme/tools/commits/HEAD"
    assert seen[1] == f"https://api.github.com/repos/acme/tools/git/trees/{SHA}?recursive=1"
    assert sorted(u.rsplit(SHA + "/", 1)[1] for u in raw_requests(seen)) == ["skills/pdf/SKILL.md", "skills/pdf/ref/guide.md"]
    assert not any("codeload" in u for u in seen)
    assert set(seen) <= set(guarded)  # every request went through the guard
    assert len(guarded) == len(seen)


async def test_a_huge_repository_with_a_folder_url_works(guarded):
    files = {**REPO, **BIG, "skills/doc/SKILL.md": skill_md("doc", "Docs. Use for docs.")}
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/tree/main/skills/doc", client_factory=github(files, sizes=BIG_SIZES)
    )
    assert pkg.name == "doc"
    assert pkg.source_ref == f"https://github.com/acme/tools/tree/main/skills/doc@{SHA}"


async def test_github_tree_url_with_a_path_picks_that_folder(guarded):
    other = {**REPO, "skills/xls/SKILL.md": skill_md("xls", "Sheets. Use for sheets.")}
    pkg = await remote.import_from_url("https://github.com/acme/tools/tree/main/skills/xls", client_factory=github(other))
    assert pkg.name == "xls"


async def test_a_root_with_many_skills_lists_candidates_without_downloading_files(guarded):
    seen: List[str] = []
    many = {f"skills/s{i:02d}/SKILL.md": skill_md(f"s{i:02d}") for i in range(60)}
    with pytest.raises(spec.MultipleSkills) as exc:
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(many, seen=seen))
    assert len(exc.value.candidates) == remote.MAX_CANDIDATES == 50 and exc.value.total == 60
    assert exc.value.candidates[0] == "skills/s00"
    assert raw_requests(seen) == []  # nothing was downloaded to build the list
    # choosing one imports it
    pkg = await remote.import_from_url("https://github.com/acme/tools", path="skills/s07", client_factory=github(many))
    assert pkg.name == "s07"


async def test_github_branch_names_with_slashes(guarded):
    seen: List[str] = []
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/tree/feature/x/skills/pdf", client_factory=github(REPO, refs={"feature": 404}, seen=seen)
    )
    assert pkg.name == "pdf"
    assert seen[0].endswith("/commits/feature") and seen[1].endswith("/commits/feature/x")


async def test_github_blob_url_of_a_skill_md_uses_its_folder(guarded):
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/blob/main/skills/pdf/SKILL.md", client_factory=github(REPO)
    )
    assert pkg.name == "pdf"


async def test_github_repo_whose_root_is_the_skill(guarded):
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools.git", client_factory=github({"SKILL.md": skill_md("whole-repo"), "a.md": b"a", "sub/b.md": b"b"})
    )
    assert pkg.name == "whole-repo" and sorted(pkg.files) == ["SKILL.md", "a.md", "sub/b.md"]


async def test_a_truncated_tree_falls_back_to_listing_the_folder(guarded):
    seen: List[str] = []
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/tree/main/skills/pdf",
        client_factory=github(REPO, tree={"truncated": True, "tree": []}, seen=seen),
    )
    assert pkg.name == "pdf" and sorted(pkg.files) == ["SKILL.md", "ref/guide.md"]
    listed = [u for u in seen if "/contents/" in u]
    assert listed[0].endswith(f"/contents/skills/pdf?ref={SHA}") and any(u.endswith("skills/pdf/ref?ref=" + SHA) for u in listed)


async def test_a_truncated_tree_without_a_folder_asks_for_a_folder_link(guarded):
    with pytest.raises(FetchError, match="too large to list whole; link a single skill folder"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(REPO, tree={"truncated": True, "tree": []}))


async def test_a_tree_answer_over_the_cap_is_treated_as_truncated(guarded, monkeypatch):
    monkeypatch.setattr(remote, "TREE_MAX_BYTES", 50)
    pkg = await remote.import_from_url("https://github.com/acme/tools/tree/main/skills/pdf", client_factory=github(REPO))
    assert pkg.name == "pdf"


async def test_the_contents_fallback_refuses_symlinks_and_stays_bounded(guarded, monkeypatch):
    trunc = {"truncated": True, "tree": []}
    with pytest.raises(spec.SkillError, match="symbolic link"):
        await remote.import_from_url(
            "https://github.com/acme/tools/tree/main/skills/pdf",
            client_factory=github({**REPO, "skills/pdf/ln": b"x"}, tree=trunc, modes={"skills/pdf/ln": "120000"}),
        )
    monkeypatch.setattr(remote, "MAX_LIST_REQUESTS", 1)
    with pytest.raises(FetchError, match="too many files"):
        await remote.import_from_url("https://github.com/acme/tools/tree/main/skills/pdf", client_factory=github(REPO, tree=trunc))


async def test_an_oversize_file_is_refused_before_anything_is_downloaded(guarded):
    seen: List[str] = []
    with pytest.raises(spec.SkillError, match=r"ref/guide.md is larger than 1024 KB"):
        await remote.import_from_url(
            "https://github.com/acme/tools", client_factory=github(REPO, sizes={"skills/pdf/ref/guide.md": 5 * 1024 * 1024}, seen=seen)
        )
    assert raw_requests(seen) == []


async def test_a_folder_over_the_total_limit_is_refused_before_downloading(guarded):
    seen: List[str] = []
    files = {"skills/p/SKILL.md": skill_md("p")}
    sizes = {}
    for i in range(6):
        files[f"skills/p/f{i}.md"] = b"x"
        sizes[f"skills/p/f{i}.md"] = 1000 * 1000
    with pytest.raises(spec.SkillError, match="skill folder is larger than 5 MB"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(files, sizes=sizes, seen=seen))
    assert raw_requests(seen) == []


async def test_too_many_files_are_refused_before_downloading(guarded):
    seen: List[str] = []
    files = {"skills/p/SKILL.md": skill_md("p"), **{f"skills/p/f{i}.md": b"x" for i in range(spec.MAX_FILES + 60)}}
    with pytest.raises(spec.SkillError, match="more than 100 files"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(files, seen=seen))
    assert raw_requests(seen) == []


async def test_symlink_and_submodule_entries_in_the_skill_are_refused(guarded):
    seen: List[str] = []
    with pytest.raises(spec.SkillError, match="symbolic link"):
        await remote.import_from_url(
            "https://github.com/acme/tools",
            client_factory=github({**REPO, "skills/pdf/evil": b"/etc/passwd"}, modes={"skills/pdf/evil": "120000"}, seen=seen),
        )
    assert raw_requests(seen) == []
    with pytest.raises(spec.SkillError, match="submodule"):
        await remote.import_from_url(
            "https://github.com/acme/tools",
            client_factory=github({**REPO, "skills/pdf/mod": b""}, modes={"skills/pdf/mod": "160000"}),
        )


async def test_symlinks_outside_the_skill_do_not_matter(guarded):
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools", client_factory=github(REPO, modes={"link": "120000"})
    )
    assert pkg.name == "pdf"


async def test_downloaded_files_get_the_same_validation_as_uploads(guarded):
    bad = {"skills/pdf/SKILL.md": skill_md("other-name"), "skills/pdf/a.md": b"a"}
    with pytest.raises(spec.SkillError, match="does not match the folder"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(bad))


async def test_a_raw_file_over_the_cap_is_cut_off_even_if_the_tree_lied(guarded):
    files = {"skills/pdf/SKILL.md": skill_md("pdf"), "skills/pdf/big.md": b"x" * (spec.MAX_FILE_BYTES + 10)}
    with pytest.raises(FetchError, match="too large|larger than"):
        await remote.import_from_url(
            "https://github.com/acme/tools", client_factory=github(files, sizes={"skills/pdf/big.md": 10})
        )


async def test_github_errors_are_readable(guarded):
    with pytest.raises(FetchError, match="could not find"):
        await remote.import_from_url("https://github.com/acme/none", client_factory=github({}, refs={"HEAD": 404}))
    with pytest.raises(FetchError, match="GitHub URL"):
        await remote.import_from_url("https://github.com/acme", client_factory=github({}))
    with pytest.raises(spec.SkillError, match="no SKILL.md"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github({"README.md": b"x"}))
    with pytest.raises(spec.SkillError, match="There is no SKILL.md in docs"):
        await remote.import_from_url("https://github.com/acme/tools/tree/main/docs", client_factory=github(REPO))


@pytest.mark.parametrize(
    "status,headers",
    [(403, {"x-ratelimit-remaining": "0"}), (429, {}), (403, {"retry-after": "60"})],
)
async def test_the_rate_limit_has_its_own_message(guarded, status, headers):
    with pytest.raises(remote.RateLimited, match="rate limit for unauthenticated requests was reached; try again later"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(REPO, rate=(status, headers)))


async def test_a_plain_403_is_an_access_error_not_a_rate_limit(guarded):
    with pytest.raises(FetchError, match="refused the request") as exc:
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(REPO, rate=(403, {})))
    assert not isinstance(exc.value, remote.RateLimited)


async def test_the_api_answer_is_not_trusted(guarded):
    def handler(request):
        return httpx.Response(200, json={"sha": "../../evil"})

    with pytest.raises(FetchError, match="could not be read"):
        await remote.import_from_url("https://github.com/acme/tools", client_factory=factory(handler))


# -- direct archives ----------------------------------------------------------------------------


def direct(data: bytes, seen: List[str] = None):
    def handler(request):
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, content=data)

    return factory(handler)


async def test_direct_zip_url(guarded):
    data = zip_of({"pdf/SKILL.md": skill_md("pdf"), "pdf/a.md": b"a"})
    pkg = await remote.import_from_url("https://example.com/dl/pdf.zip?x=1#frag", client_factory=direct(data))
    assert pkg.name == "pdf" and pkg.source == "url"
    assert pkg.source_ref.startswith("https://example.com/dl/pdf.zip?x=1@sha256:")
    assert guarded == ["https://example.com/dl/pdf.zip?x=1#frag"]


async def test_direct_zip_with_two_skills_lists_them(guarded):
    data = zip_of({"a/SKILL.md": skill_md("a"), "b/SKILL.md": skill_md("b")})
    with pytest.raises(spec.MultipleSkills) as exc:
        await remote.import_from_url("https://example.com/x.skill", client_factory=direct(data))
    assert exc.value.candidates == ["a", "b"]


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/x.zip",  # not https
        "ftp://example.com/x.zip",
        "file:///etc/passwd",
        "https://example.com/page.html",  # not an archive, not GitHub
        "",
    ],
)
async def test_unsupported_urls_are_refused_before_any_request(url, guarded):
    def boom(request):  # pragma: no cover - must not be called
        raise AssertionError("no request expected")

    with pytest.raises(spec.SkillError):
        await remote.import_from_url(url, client_factory=factory(boom))


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/x.zip",
        "https://evil.internal/x.zip",
        "https://169.254.169.254/latest/x.zip",
        "https://user:pw@example.com/x.zip",
    ],
)
async def test_disallowed_hosts_are_refused_by_the_guard(url, monkeypatch):
    """The real guard (no fake): IP literals and credentials never reach the network."""
    def boom(request):  # pragma: no cover
        raise AssertionError("no request expected")

    with pytest.raises(FetchError, match="not allowed|credentials"):
        await remote.import_from_url(url, client_factory=factory(boom))


async def test_a_redirect_to_a_disallowed_host_is_refused(guarded):
    hits: List[str] = []

    def handler(request):
        hits.append(str(request.url))
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta.zip"})
        raise AssertionError("the redirect target must not be requested")

    with pytest.raises(FetchError, match="not allowed"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(handler))
    assert hits == ["https://example.com/x.zip"]
    assert guarded[-1] == "https://169.254.169.254/latest/meta.zip"


async def test_a_redirect_to_http_is_refused(guarded):
    def handler(request):
        return httpx.Response(301, headers={"location": "http://example.com/x.zip"})

    with pytest.raises(FetchError, match="https"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(handler))


async def test_allowed_redirects_are_followed_and_guarded_each_hop(guarded):
    data = zip_of({"SKILL.md": skill_md("moved")})

    def handler(request):
        if request.url.path == "/x.zip":
            return httpx.Response(302, headers={"location": "/real/x.zip"})
        return httpx.Response(200, content=data)

    pkg = await remote.import_from_url("https://example.com/x.zip", client_factory=factory(handler))
    assert pkg.name == "moved"
    assert guarded == ["https://example.com/x.zip", "https://example.com/real/x.zip"]


async def test_redirect_loops_stop(guarded):
    def handler(request):
        return httpx.Response(302, headers={"location": "https://example.com/again.zip"})

    with pytest.raises(FetchError, match="too many times"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(handler))
    assert len(guarded) == remote.MAX_REDIRECTS + 1


async def test_oversize_downloads_are_cut_off(guarded, monkeypatch):
    monkeypatch.setattr(spec, "MAX_UPLOAD_BYTES", 1000)
    monkeypatch.setattr(remote.spec, "MAX_UPLOAD_BYTES", 1000)

    # a declared length over the cap
    def declared(request):
        return httpx.Response(200, headers={"content-length": "5000"}, content=b"x" * 10)

    with pytest.raises(FetchError, match="larger than|too large"):
        await remote.fetch_bytes("https://example.com/x.zip", max_bytes=1000, client_factory=factory(declared))

    # a body that is longer than it says (or says nothing): counted as received
    def streamed(request):
        return httpx.Response(200, content=b"x" * 5000)

    with pytest.raises(FetchError, match="larger than|too large"):
        await remote.fetch_bytes("https://example.com/x.zip", max_bytes=1000, client_factory=factory(streamed))


async def test_the_ten_megabyte_cap_applies_to_archives(guarded):
    big = b"x" * (spec.MAX_UPLOAD_BYTES + 1)
    with pytest.raises(FetchError, match="10 MB"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=direct(big))


async def test_timeouts_and_network_errors_become_readable_errors(guarded):
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(FetchError, match="too long"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(slow))
    with pytest.raises(FetchError, match="Could not download"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(down))


async def test_not_a_zip_and_http_errors(guarded):
    with pytest.raises(spec.SkillError, match="not a valid zip"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=direct(b"<html>"))

    def missing(request):
        return httpx.Response(404)

    with pytest.raises(FetchError, match="404"):
        await remote.import_from_url("https://example.com/x.zip", client_factory=factory(missing))


# -- the HTTP API -------------------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch, service):
    async def _service():
        return service

    monkeypatch.setattr(routes, "_service", _service)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="alice", is_active=True)
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)


def fake_import(monkeypatch, handler):
    async def fn(url, *, path=None, client_factory=None):
        return handler(url, path)

    monkeypatch.setattr(routes.remote, "import_from_url", fn)


def pkg_for(name="pdf", ref=f"https://github.com/a/b@{SHA}"):
    p = spec.package_from_skill_md(skill_md(name))
    p.source, p.source_ref, p.pinned_url = "url", ref, f"https://github.com/a/b/tree/{SHA}"
    return p


def test_import_preview_from_a_url_saves_nothing(api, monkeypatch, store):
    fake_import(monkeypatch, lambda url, path: pkg_for())
    r = api.post("/api/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "pdf" and body["source"] == "url" and body["source_ref"].endswith(SHA)
    assert body["pinned_url"] == f"https://github.com/a/b/tree/{SHA}"
    assert store.rows == {}


def test_import_with_several_skills_is_a_422_that_lists_them(api, monkeypatch):
    def many(url, path):
        raise spec.MultipleSkills(["skills/a", "skills/b"])

    fake_import(monkeypatch, many)
    r = api.post("/api/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code == 422
    assert r.json()["candidates"] == ["skills/a", "skills/b"]
    assert "skills/a" in r.json()["detail"]


def test_the_chosen_path_is_passed_on(api, monkeypatch):
    seen = {}

    def one(url, path):
        seen.update(url=url, path=path)
        return pkg_for()

    fake_import(monkeypatch, one)
    assert api.post("/api/skills/import", json={"url": "https://github.com/a/b", "path": "skills/a"}).status_code == 200
    assert seen == {"url": "https://github.com/a/b", "path": "skills/a"}


def test_import_errors_are_422_with_the_reason(api, monkeypatch):
    def bad(url, path):
        raise FetchError("URL is not allowed: the host must be a publicly reachable http(s) address")

    fake_import(monkeypatch, bad)
    r = api.post("/api/skills/import", json={"url": "https://127.0.0.1/x.zip"})
    assert r.status_code == 422 and "not allowed" in r.json()["detail"]


def test_saving_from_a_url_is_disabled_and_remembers_the_source(api, monkeypatch):
    fake_import(monkeypatch, lambda url, path: pkg_for())
    r = api.post("/api/skills", json={"url": f"https://github.com/a/b/tree/{SHA}", "expect_ref": f"https://github.com/a/b@{SHA}"})
    assert r.status_code == 201
    item = r.json()
    assert item["enabled"] is False and item["origin"] == "url" and item["source_ref"].endswith("@" + SHA)


def test_saving_fails_when_the_url_changed_since_the_review(api, monkeypatch):
    fake_import(monkeypatch, lambda url, path: pkg_for(ref="https://github.com/a/b@" + "b" * 40))
    r = api.post("/api/skills", json={"url": "https://github.com/a/b", "expect_ref": f"https://github.com/a/b@{SHA}"})
    assert r.status_code == 422 and "changed" in r.json()["detail"]


def test_a_url_import_uses_the_same_name_rules(api, monkeypatch):
    fake_import(monkeypatch, lambda url, path: pkg_for())
    assert api.post("/api/skills", json={"url": "https://github.com/a/b"}).status_code == 201
    assert api.post("/api/skills", json={"url": "https://github.com/a/b"}).status_code == 409
    again = api.post("/api/skills/import", json={"url": "https://github.com/a/b"}).json()
    assert again["exists"] is True


def test_json_body_is_still_the_editor_without_a_url(api):
    r = api.post("/api/skills/import", json={"name": "ed", "description": "Edit. Use it.", "body": "x"})
    assert r.status_code == 200 and r.json()["source"] == "editor"
    assert json.dumps(r.json()["pinned_url"]) == '""'


def test_updating_a_skill_from_its_url_replaces_it_and_switches_it_off(api, monkeypatch, store):
    fake_import(monkeypatch, lambda url, path: pkg_for())
    api.post("/api/skills", json={"url": "https://github.com/a/b"})
    api.patch("/api/skills/user/pdf", json={"enabled": True})
    newer = "c" * 40
    fake_import(monkeypatch, lambda url, path: pkg_for(ref=f"https://github.com/a/b@{newer}"))
    r = api.put("/api/skills/user/pdf", json={"url": "https://github.com/a/b"})
    assert r.status_code == 200
    item = r.json()
    assert item["enabled"] is False and item["version"] == 2 and item["source_ref"].endswith(newer)


def test_updating_from_a_url_that_serves_another_skill_is_refused(api, monkeypatch):
    fake_import(monkeypatch, lambda url, path: pkg_for())
    api.post("/api/skills", json={"url": "https://github.com/a/b"})
    fake_import(monkeypatch, lambda url, path: pkg_for(name="other"))
    r = api.put("/api/skills/user/pdf", json={"url": "https://github.com/a/b"})
    assert r.status_code == 422 and "not 'pdf'" in r.json()["detail"]


def test_a_draft_from_sparky_is_listed_as_such(api, service, store):
    import asyncio

    from sparky.skills import drafts

    out = asyncio.run(
        drafts.draft_skill(
            "from-chat", "Drafted. Use it.", "# x", None,
            user_id="alice", thread_id="chat-42", user_text="make a skill", service=service,
        )
    )
    assert out.startswith("Saved")
    item = next(i for i in api.get("/api/skills").json() if i["name"] == "from-chat")
    assert item["origin"] == "sparky" and item["source_ref"] == "chat-42" and item["enabled"] is False


def test_a_capped_candidate_list_says_so(api, monkeypatch):
    def many(url, path):
        raise spec.MultipleSkills([f"s{i}" for i in range(50)], total=80)

    fake_import(monkeypatch, many)
    r = api.post("/api/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code == 422 and r.json()["total"] == 80 and len(r.json()["candidates"]) == 50
    assert "Showing 50 of 80" in r.json()["detail"]
