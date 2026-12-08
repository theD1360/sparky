"""``/api/admin/skills``: server skills on disk, turning skills off for everyone, admin only."""

from __future__ import annotations

import io
import stat
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from conftest import skill_md
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user, get_db
from servers.chat import app
from servers.chat.routes import skills as skill_routes
from sparky.skills import spec

ALICE = SimpleNamespace(id="alice", is_active=True)
ROOT = "/api/admin/skills"


@pytest.fixture
def api(monkeypatch, service):
    """A test client whose user's roles are chosen per test (``api.roles = [...]``)."""

    async def _service():
        return service

    async def _db():
        yield object()

    monkeypatch.setattr(skill_routes, "_service", _service)
    app.dependency_overrides[get_current_user] = lambda: ALICE
    app.dependency_overrides[get_db] = _db
    client = TestClient(app)
    client.roles = ["admin"]
    from services.permissions import ALL_SITE_PERMISSIONS

    async def _permissions(_db, _id):
        return set(ALL_SITE_PERMISSIONS) if "admin" in client.roles else set()

    with patch("services.permissions.resolve_site_permissions", new=_permissions):
        yield client
    app.dependency_overrides.clear()


def editor(name="house-rules", description="House rules. Use for the company.", body="# Rules\nBe nice."):
    return {"name": name, "description": description, "body": body}


def zip_of(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, data in entries.items():
            info = zipfile.ZipInfo(path)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, data)
    return buf.getvalue()


# -- who may call it ----------------------------------------------------------------------------

CALLS = [
    ("GET", ROOT, None),
    ("GET", f"{ROOT}/built-in/deep-dive", None),
    ("GET", f"{ROOT}/built-in/deep-dive/files/SKILL.md", None),
    ("POST", f"{ROOT}/import", editor()),
    ("POST", ROOT, editor()),
    ("PUT", f"{ROOT}/server/company-style", {"description": "x. Use it."}),
    ("PATCH", f"{ROOT}/built-in/deep-dive", {"enabled": False}),
    ("DELETE", f"{ROOT}/server/company-style", None),
]


@pytest.mark.parametrize("method,path,body", CALLS, ids=[f"{m} {p}" for m, p, _ in CALLS])
def test_non_admins_get_403_and_nothing_changes(api, dirs, settings, method, path, body):
    api.roles = ["user"]
    r = api.request(method, path, json=body)
    assert r.status_code == 403 and "Insufficient permissions" in r.text
    assert settings.keys == set()
    assert sorted(p.name for p in dirs["server"].iterdir()) == ["company-style"]


@pytest.mark.parametrize("method,path,body", CALLS, ids=[f"{m} {p}" for m, p, _ in CALLS])
def test_signed_out_callers_are_rejected(service, monkeypatch, method, path, body):
    app.dependency_overrides.pop(get_current_user, None)
    assert TestClient(app).request(method, path, json=body).status_code in (401, 403)


def test_every_skills_admin_route_is_admin_gated():
    """Each route depends on ``require_permission("skills.manage")`` (the generic guard test in
    tests/server checks the whole router too); the CALLS above exercise all of them."""
    from servers.chat.routes import admin as admin_routes

    routes = [r for r in admin_routes.router.routes if r.path.startswith(ROOT)]
    assert len(routes) == len({(tuple(r.methods), r.path) for r in routes}) >= 8
    for r in routes:
        required = [
            d.call.required_permissions
            for d in r.dependant.dependencies
            if hasattr(d.call, "required_permissions")
        ]
        assert required == [("skills.manage",)], f"{r.path} is not gated by skills.manage"


# -- listing and reading ------------------------------------------------------------------------


def test_list_shows_built_in_and_server_skills_with_the_setting_for_everyone(api, settings):
    settings.keys = {"built-in/solve-problem"}
    items = {(i["source"], i["name"]): i for i in api.get(ROOT).json()}
    assert set(items) == {("built-in", "deep-dive"), ("built-in", "solve-problem"), ("server", "company-style")}
    assert items[("built-in", "deep-dive")]["enabled"] is True
    assert items[("built-in", "solve-problem")]["enabled"] is False  # still listed for the admin
    assert items[("server", "company-style")]["files"] == 1


def test_get_one_skill_even_when_it_is_off(api, settings):
    settings.keys = {"built-in/deep-dive"}
    got = api.get(f"{ROOT}/built-in/deep-dive").json()
    assert got["enabled"] is False and "Instructions for deep-dive" in got["skill_md"]
    assert {f["path"] for f in got["file_list"]} == {"SKILL.md", "ref/guide.md"}
    assert api.get(f"{ROOT}/built-in/deep-dive/files/ref/guide.md").text == "# guide"
    assert api.get(f"{ROOT}/built-in/deep-dive/files/../../etc/passwd").status_code == 404
    assert api.get(f"{ROOT}/user/deep-dive").status_code == 404
    assert api.get(f"{ROOT}/built-in/Bad..Name").status_code == 404


# -- adding server skills -----------------------------------------------------------------------


def test_adding_a_server_skill_from_the_editor_writes_the_folder(api, dirs, service):
    r = api.post(ROOT, json=editor())
    assert r.status_code == 201 and r.json()["name"] == "house-rules" and r.json()["enabled"] is True
    folder = dirs["server"] / "house-rules"
    assert (folder / "SKILL.md").read_text().startswith("---\nname: house-rules")
    assert sorted(p.name for p in dirs["server"].iterdir()) == ["company-style", "house-rules"]  # no temp folders left
    assert "house-rules" in service.disk_skills("server")


def test_adding_from_an_upload_with_files(api, dirs):
    data = zip_of({"pdf-forms/SKILL.md": skill_md("pdf-forms"), "pdf-forms/ref/a.md": b"# a"})
    assert api.post(f"{ROOT}/import", files={"file": ("pdf.zip", data, "application/zip")}).json()["name"] == "pdf-forms"
    assert not (dirs["server"] / "pdf-forms").exists()  # a preview writes nothing
    assert api.post(ROOT, files={"file": ("pdf.zip", data, "application/zip")}).status_code == 201
    assert (dirs["server"] / "pdf-forms" / "ref" / "a.md").read_text() == "# a"


def test_adding_from_a_url_goes_through_the_same_import(api, dirs, monkeypatch):
    seen = {}

    async def fake(url, *, path=None, client_factory=None):
        seen["url"] = url
        pkg = spec.package_from_skill_md(skill_md("from-url"))
        pkg.source, pkg.source_ref = "url", "https://example.com/x.zip@sha256:abc"
        return pkg

    monkeypatch.setattr(skill_routes.remote, "import_from_url", fake)
    preview = api.post(f"{ROOT}/import", json={"url": "https://example.com/x.zip"}).json()
    assert preview["source"] == "url" and preview["exists"] is False
    assert api.post(ROOT, json={"url": "https://example.com/x.zip"}).status_code == 201
    assert seen["url"] == "https://example.com/x.zip" and (dirs["server"] / "from-url" / "SKILL.md").exists()


def test_a_url_with_several_skills_is_a_422_with_candidates(api, monkeypatch):
    async def fake(url, *, path=None, client_factory=None):
        raise spec.MultipleSkills(["a", "b"])

    monkeypatch.setattr(skill_routes.remote, "import_from_url", fake)
    r = api.post(f"{ROOT}/import", json={"url": "https://github.com/o/r"})
    assert r.status_code == 422 and r.json()["candidates"] == ["a", "b"]


def test_the_preview_says_what_a_server_skill_would_replace(api):
    p = api.post(f"{ROOT}/import", json=editor("deep-dive")).json()
    assert p["replaces"] == "built-in" and p["exists"] is False
    assert api.post(f"{ROOT}/import", json=editor("company-style")).json()["exists"] is True


def test_the_same_validation_as_for_users(api, dirs):
    assert api.post(ROOT, json=editor("Bad Name")).status_code == 422
    assert api.post(ROOT, json=editor(description="")).status_code == 422
    assert api.post(ROOT, json={**editor(), "files": {"../evil": "x"}}).status_code == 422
    bad = zip_of({"x/SKILL.md": skill_md("x"), "x/../../evil.md": b"x"})
    assert api.post(ROOT, files={"file": ("x.zip", bad, "application/zip")}).status_code == 422
    link = io.BytesIO()
    with zipfile.ZipFile(link, "w") as zf:
        zf.writestr("x/SKILL.md", skill_md("x"))
        info = zipfile.ZipInfo("x/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    assert api.post(ROOT, files={"file": ("x.zip", link.getvalue(), "application/zip")}).status_code == 422
    assert sorted(p.name for p in dirs["server"].iterdir()) == ["company-style"]


def test_a_duplicate_server_skill_is_409(api):
    assert api.post(ROOT, json=editor("company-style")).status_code == 409


def test_a_server_skill_may_replace_a_built_in_one_for_everyone(api, service):
    assert api.post(ROOT, json=editor("deep-dive", description="Company deep dive. Use it.")).status_code == 201
    assert service.disk_skills("server")["deep-dive"].description.startswith("Company deep dive")


def test_an_unwritable_skills_folder_is_a_clear_500(api, service, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("x")
    service._dirs = {**service._dirs, "server": blocker / "inside"}
    r = api.post(ROOT, json=editor())
    assert r.status_code == 500 and "cannot be written" in r.json()["detail"]


# -- editing and deleting -----------------------------------------------------------------------


def test_editing_a_server_skill_replaces_it_whole(api, dirs):
    r = api.put(f"{ROOT}/server/company-style", json={"description": "New house style. Use it.", "files": {"ref/extra.md": "more"}})
    assert r.status_code == 200 and r.json()["description"] == "New house style. Use it."
    assert (dirs["server"] / "company-style" / "ref" / "extra.md").read_text() == "more"
    assert "New house style" in (dirs["server"] / "company-style" / "SKILL.md").read_text()
    r = api.put(f"{ROOT}/server/company-style", json={"files": {"ref/extra.md": None}})
    assert r.status_code == 200 and not (dirs["server"] / "company-style" / "ref" / "extra.md").exists()
    assert sorted(p.name for p in dirs["server"].iterdir()) == ["company-style"]


def test_editing_cannot_rename_or_break_a_skill_and_leaves_it_intact(api, dirs):
    before = (dirs["server"] / "company-style" / "SKILL.md").read_text()
    assert api.put(f"{ROOT}/server/company-style", json={"skill_md": "---\nname: other\ndescription: x. y.\n---\n"}).status_code == 422
    assert api.put(f"{ROOT}/server/company-style", json={"skill_md": "no frontmatter"}).status_code == 422
    assert api.put(f"{ROOT}/server/nope", json={"description": "x. y."}).status_code == 404
    assert api.put(f"{ROOT}/built-in/deep-dive", json={"description": "x. y."}).status_code in (404, 405)
    assert (dirs["server"] / "company-style" / "SKILL.md").read_text() == before


def test_updating_a_server_skill_from_a_url(api, dirs, monkeypatch):
    async def fake(url, *, path=None, client_factory=None):
        pkg = spec.package_from_skill_md(skill_md("company-style", "Updated from URL. Use it."))
        pkg.source, pkg.source_ref = "url", "https://example.com/x.zip@sha256:abc"
        return pkg

    monkeypatch.setattr(skill_routes.remote, "import_from_url", fake)
    r = api.put(f"{ROOT}/server/company-style", json={"url": "https://example.com/x.zip"})
    assert r.status_code == 200 and "Updated from URL" in r.json()["description"]


def test_deleting_a_server_skill_removes_its_folder_and_its_off_switch(api, dirs, settings):
    settings.keys = {"server/company-style", "built-in/deep-dive"}
    assert api.delete(f"{ROOT}/server/company-style").json() == {"deleted": True, "name": "company-style"}
    assert not (dirs["server"] / "company-style").exists()
    assert settings.keys == {"built-in/deep-dive"}
    assert api.delete(f"{ROOT}/server/company-style").status_code == 404


def test_built_in_skills_cannot_be_deleted(api, dirs):
    r = api.delete(f"{ROOT}/built-in/deep-dive")
    assert r.status_code == 422 and "turn them off" in r.json()["detail"]
    assert (dirs["built-in"] / "deep-dive" / "SKILL.md").exists()
    assert api.delete(f"{ROOT}/server/..%2F..%2Fbuilt-in").status_code in (404, 422)


# -- turning skills off for everyone ------------------------------------------------------------


def test_turning_a_skill_off_for_everyone_removes_it_from_every_users_list(api, service, settings):
    assert api.patch(f"{ROOT}/built-in/deep-dive", json={"enabled": False}).json()["enabled"] is False
    assert settings.keys == {"built-in/deep-dive"} and settings.by == "alice"
    listed = {(i["source"], i["name"]) for i in api.get("/api/skills").json()}
    assert ("built-in", "deep-dive") not in listed and ("built-in", "solve-problem") in listed
    assert api.get("/api/skills/built-in/deep-dive").status_code == 404
    assert api.get("/api/skills/built-in/deep-dive/files/SKILL.md").status_code == 404
    # users cannot switch it back on for themselves
    assert api.patch("/api/skills/built-in/deep-dive", json={"enabled": True}).status_code == 404


def test_turning_it_back_on_restores_it(api, settings):
    api.patch(f"{ROOT}/server/company-style", json={"enabled": False})
    assert "server/company-style" in settings.keys
    api.patch(f"{ROOT}/server/company-style", json={"enabled": True})
    assert settings.keys == set()
    assert ("server", "company-style") in {(i["source"], i["name"]) for i in api.get("/api/skills").json()}


def test_what_remains_on_is_still_the_users_to_toggle(api, settings):
    api.patch(f"{ROOT}/built-in/deep-dive", json={"enabled": False})
    assert api.patch("/api/skills/built-in/solve-problem", json={"enabled": False}).json()["enabled"] is False
    assert api.patch("/api/skills/built-in/solve-problem", json={"enabled": True}).json()["enabled"] is True


def test_unknown_skills_and_sources_are_404(api):
    assert api.patch(f"{ROOT}/built-in/missing", json={"enabled": False}).status_code == 404
    assert api.patch(f"{ROOT}/user/deep-dive", json={"enabled": False}).status_code == 404
    assert api.patch(f"{ROOT}/built-in/deep-dive", json={}).status_code == 422


async def test_a_users_skill_of_the_same_name_no_longer_replaces_anything(service, settings):
    await service.create("alice", spec.package_from_skill_md(skill_md("deep-dive")))
    await service.set_enabled("alice", "user", "deep-dive", True)
    assert (await service.get("alice", "user", "deep-dive")) is not None
    settings.keys = {"built-in/deep-dive"}
    service.invalidate()
    entries = {(e["source"], e["name"]): e for e in await service.list_for_user("alice")}
    assert ("built-in", "deep-dive") not in entries
    assert entries[("user", "deep-dive")]["in_prompt"] is True and entries[("user", "deep-dive")]["overridden_by"] is None
    assert await service.clash("deep-dive") is None
    assert await service.read_file("alice", "built-in", "deep-dive", "SKILL.md") is None


def test_the_disabled_list_is_read_with_a_failing_store_safely(service):
    class Broken:
        async def get_disabled_skills(self):
            raise RuntimeError("db down")

    service.server_settings = Broken()
    service.invalidate()
    import asyncio

    assert asyncio.run(service.admin_disabled()) == set()
