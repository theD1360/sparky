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


def github(repo_zip: bytes, *, refs: Dict[str, int] = None, seen: List[str] = None):
    """A fake GitHub: commits API (by ref -> status; default 200 for any) and codeload."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        if request.url.host == "api.github.com":
            ref = url.split("/commits/", 1)[1]
            status = (refs or {}).get(ref, 200)
            if status != 200:
                return httpx.Response(status, json={"message": "nope"})
            return httpx.Response(200, json={"sha": SHA})
        if request.url.host == "codeload.github.com":
            assert url.endswith("/zip/" + SHA)
            return httpx.Response(200, content=repo_zip)
        return httpx.Response(404)

    return factory(handler)


REPO = {
    "repo-" + SHA + "/README.md": b"# repo",
    "repo-" + SHA + "/skills/pdf/SKILL.md": skill_md("pdf", "Fill PDFs. Use for PDFs."),
    "repo-" + SHA + "/skills/pdf/ref/guide.md": b"# guide",
    "repo-" + SHA + "/docs/big.bin": b"\x00" * (2 * 1024 * 1024),
    "repo-" + SHA + "/link": b"/etc/passwd",
}


# -- GitHub ------------------------------------------------------------------------------------


async def test_github_repo_url_finds_the_single_skill_and_pins_the_commit(guarded):
    seen: List[str] = []
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools", client_factory=github(zip_of(REPO, symlinks={"repo-" + SHA + "/link"}), seen=seen)
    )
    assert pkg.name == "pdf" and pkg.source == "url"
    assert sorted(pkg.files) == ["SKILL.md", "ref/guide.md"]
    assert pkg.source_ref == f"https://github.com/acme/tools@{SHA}"
    assert pkg.pinned_url == f"https://github.com/acme/tools/tree/{SHA}"
    assert seen[0] == "https://api.github.com/repos/acme/tools/commits/HEAD"
    assert seen[1] == f"https://codeload.github.com/acme/tools/zip/{SHA}"
    # every request went through the guard
    assert guarded == seen


async def test_github_tree_url_with_a_path_picks_that_folder(guarded):
    other = {**REPO, "repo-" + SHA + "/skills/xls/SKILL.md": skill_md("xls", "Sheets. Use for sheets.")}
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/tree/main/skills/xls", client_factory=github(zip_of(other))
    )
    assert pkg.name == "xls"
    assert pkg.source_ref == f"https://github.com/acme/tools/tree/main/skills/xls@{SHA}"


async def test_github_with_several_skills_lists_them(guarded):
    other = {**REPO, "repo-" + SHA + "/skills/xls/SKILL.md": skill_md("xls", "Sheets. Use for sheets.")}
    with pytest.raises(spec.MultipleSkills) as exc:
        await remote.import_from_url("https://github.com/acme/tools", client_factory=github(zip_of(other)))
    assert exc.value.candidates == ["skills/pdf", "skills/xls"]
    # choosing one imports it
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools", path="skills/xls", client_factory=github(zip_of(other))
    )
    assert pkg.name == "xls"


async def test_github_branch_names_with_slashes(guarded):
    seen: List[str] = []
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/tree/feature/x/skills/pdf",
        client_factory=github(zip_of(REPO), refs={"feature": 404}, seen=seen),
    )
    assert pkg.name == "pdf"
    assert seen[0].endswith("/commits/feature") and seen[1].endswith("/commits/feature/x")


async def test_github_blob_url_of_a_skill_md_uses_its_folder(guarded):
    pkg = await remote.import_from_url(
        "https://github.com/acme/tools/blob/main/skills/pdf/SKILL.md", client_factory=github(zip_of(REPO))
    )
    assert pkg.name == "pdf"


async def test_github_repo_whose_root_is_the_skill(guarded):
    root = {"r-" + SHA + "/SKILL.md": skill_md("whole-repo"), "r-" + SHA + "/a.md": b"a"}
    pkg = await remote.import_from_url("https://github.com/acme/whole.git", client_factory=github(zip_of(root)))
    assert pkg.name == "whole-repo" and sorted(pkg.files) == ["SKILL.md", "a.md"]


async def test_symlink_inside_the_chosen_skill_is_still_refused(guarded):
    bad = {**REPO, "repo-" + SHA + "/skills/pdf/evil": b"/etc/passwd"}
    with pytest.raises(spec.SkillError, match="symbolic link"):
        await remote.import_from_url(
            "https://github.com/acme/tools", client_factory=github(zip_of(bad, symlinks={"repo-" + SHA + "/skills/pdf/evil"}))
        )


async def test_github_errors_are_readable(guarded):
    with pytest.raises(FetchError, match="could not find"):
        await remote.import_from_url("https://github.com/acme/none", client_factory=github(b"", refs={"HEAD": 404}))
    with pytest.raises(FetchError, match="limiting"):
        await remote.import_from_url("https://github.com/acme/none", client_factory=github(b"", refs={"HEAD": 403}))
    with pytest.raises(FetchError, match="GitHub URL"):
        await remote.import_from_url("https://github.com/acme", client_factory=github(b""))
    with pytest.raises(spec.SkillError, match="no SKILL.md|There is no SKILL.md"):
        await remote.import_from_url(
            "https://github.com/acme/tools", client_factory=github(zip_of({"r-" + SHA + "/README.md": b"x"}))
        )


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
