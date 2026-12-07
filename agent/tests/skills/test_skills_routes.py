"""``/api/skills``: the whole HTTP surface, with per-user ownership checked on every route."""

from __future__ import annotations

import io
import stat
import zipfile
from types import SimpleNamespace

import pytest
from conftest import skill_md
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user
from servers.chat import app
from servers.chat.routes import skills as routes

ALICE = SimpleNamespace(id="alice", is_active=True)
BOB = SimpleNamespace(id="bob", is_active=True)


@pytest.fixture
def api(monkeypatch, service):
    async def _service():
        return service

    monkeypatch.setattr(routes, "_service", _service)
    current = {"user": ALICE}
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    client = TestClient(app)
    client.as_user = lambda u: current.update(user=u)
    yield client
    app.dependency_overrides.pop(get_current_user, None)


def zip_of(entries, symlinks=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, data in entries.items():
            info = zipfile.ZipInfo(path)
            mode = stat.S_IFLNK | 0o777 if path in symlinks else stat.S_IFREG | 0o644
            info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def upload(api, name, data, ctype="application/octet-stream", path="/api/skills/import"):
    return api.post(path, files={"file": (name, data, ctype)})


def editor(name="my-skill", description="Mine. Use when asked.", body="# Mine\nDo it.", **extra):
    return {"name": name, "description": description, "body": body, **extra}


def save_and_enable(api, name="my-skill", **kw):
    assert api.post("/api/skills", json=editor(name, **kw)).status_code == 201
    r = api.patch(f"/api/skills/user/{name}", json={"enabled": True})
    assert r.status_code == 200
    return r.json()


def test_auth_is_required():
    app.dependency_overrides.pop(get_current_user, None)
    c = TestClient(app)
    assert c.get("/api/skills").status_code in (401, 403)
    assert c.post("/api/skills/import", json=editor()).status_code in (401, 403)
    assert c.delete("/api/skills/user/x").status_code in (401, 403)


def test_list_shows_built_in_server_and_own_with_flags(api):
    api.post("/api/skills", json=editor())
    items = api.get("/api/skills").json()
    by = {(i["source"], i["name"]): i for i in items}
    assert set(by) == {
        ("built-in", "deep-dive"), ("built-in", "solve-problem"), ("server", "company-style"), ("user", "my-skill"),
    }
    mine = by[("user", "my-skill")]
    assert mine["enabled"] is False and mine["in_prompt"] is False and mine["overridden_by"] is None
    assert mine["origin"] == "editor" and mine["version"] == 1 and mine["files"] == 1
    assert by[("built-in", "deep-dive")]["enabled"] is True and by[("built-in", "deep-dive")]["in_prompt"] is True


def test_get_skill_returns_text_and_file_list(api):
    r = api.get("/api/skills/built-in/deep-dive")
    body = r.json()
    assert r.status_code == 200 and "name: deep-dive" in body["skill_md"]
    assert {f["path"] for f in body["file_list"]} == {"SKILL.md", "ref/guide.md"}
    f = api.get("/api/skills/built-in/deep-dive/files/ref/guide.md")
    assert f.status_code == 200 and f.text == "# guide"
    assert f.headers["content-type"].startswith("text/plain") and f.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "path",
    [
        "/api/skills/nope/deep-dive",
        "/api/skills/built-in/missing",
        "/api/skills/built-in/Bad_Name",
        "/api/skills/built-in/deep-dive/files/nope.md",
        "/api/skills/built-in/deep-dive/files/..%2Fsolve-problem%2FSKILL.md",
        "/api/skills/built-in/deep-dive/files/%2Fetc%2Fpasswd",
    ],
)
def test_unknown_things_are_404(api, path):
    assert api.get(path).status_code == 404


def test_import_preview_from_editor_json_saves_nothing(api, service):
    r = api.post("/api/skills/import", json=editor(files={"notes.md": "notes"}))
    assert r.status_code == 200
    p = r.json()
    assert p["name"] == "my-skill" and p["source"] == "editor" and p["exists"] is False and p["replaces"] is None
    assert p["skill_md"].startswith("---\nname: my-skill") and [f["path"] for f in p["files"]] == ["SKILL.md", "notes.md"]
    assert p["total_bytes"] > 0 and p["warnings"] == []
    assert all(i["source"] != "user" for i in api.get("/api/skills").json())


def test_import_preview_from_skill_md_zip_and_skill_file(api):
    md = skill_md("zip-skill", "From a zip. Use when zipped.")
    r = upload(api, "SKILL.md", md, "text/markdown")
    assert r.status_code == 200 and r.json()["name"] == "zip-skill" and r.json()["source_ref"] == "SKILL.md"
    data = zip_of({"zip-skill/SKILL.md": md, "zip-skill/ref.md": b"ref"})
    for name in ("zip-skill.zip", "zip-skill.skill"):
        r = upload(api, name, data, "application/zip")
        assert r.status_code == 200 and [f["path"] for f in r.json()["files"]] == ["SKILL.md", "ref.md"]
        assert r.json()["source_ref"] == name


def test_import_preview_reports_clashes(api):
    r = api.post("/api/skills/import", json=editor("deep-dive"))
    assert r.json()["replaces"] == "built-in"
    save_and_enable(api, "dupe")
    assert api.post("/api/skills/import", json=editor("dupe")).json()["exists"] is True


@pytest.mark.parametrize(
    "name,data,reason",
    [
        ("x.zip", b"not a zip", "valid zip"),
        ("x.txt", b"hi", "Upload a .zip"),
        ("SKILL.md", b"no frontmatter", "frontmatter"),
        ("x.zip", zip_of({"a/SKILL.md": skill_md("a"), "../x": b"1"}), "Unsafe"),
        ("x.zip", zip_of({"a/SKILL.md": skill_md("a"), "a/l": b"/etc/passwd"}, symlinks={"a/l"}), "symbolic link"),
        ("x.zip", zip_of({"other/SKILL.md": skill_md("a")}), "does not match"),
    ],
)
def test_bad_uploads_are_422_with_a_reason(api, name, data, reason):
    r = upload(api, name, data)
    assert r.status_code == 422 and reason in r.json()["detail"]
    assert upload(api, name, data, path="/api/skills").status_code == 422  # and not saved either


def test_bad_editor_fields_are_422(api):
    assert api.post("/api/skills/import", json=editor("Bad Name")).status_code == 422
    assert api.post("/api/skills/import", json=editor(description="")).status_code == 422
    assert api.post("/api/skills/import", json=editor(files={"../x": "y"})).status_code == 422
    assert api.post("/api/skills/import", content=b"[]", headers={"content-type": "application/json"}).status_code == 422


def test_oversized_upload_is_413_before_parsing(api):
    from sparky.skills import spec

    big = b"0" * (spec.MAX_UPLOAD_BYTES + 70_000)
    assert upload(api, "big.zip", big).status_code == 413


def test_zip_bomb_is_refused(api):
    from sparky.skills import spec

    entries = {"b/SKILL.md": skill_md("b")}
    for i in range(7):
        entries[f"b/f{i}.txt"] = b"a" * (spec.MAX_FILE_BYTES - 10)
    r = upload(api, "bomb.zip", zip_of(entries))
    assert r.status_code == 422 and "MB" in r.json()["detail"]


def test_save_creates_a_disabled_skill_from_editor_or_file(api):
    r = api.post("/api/skills", json=editor())
    assert r.status_code == 201 and r.json()["enabled"] is False and r.json()["source"] == "user"
    r = upload(api, "zipped.zip", zip_of({"zipped/SKILL.md": skill_md("zipped")}), path="/api/skills")
    assert r.status_code == 201 and r.json()["name"] == "zipped" and r.json()["enabled"] is False
    assert r.json()["origin"] == "upload" and r.json()["source_ref"] == "zipped.zip"


def test_saving_a_duplicate_name_is_409(api):
    api.post("/api/skills", json=editor())
    assert api.post("/api/skills", json=editor()).status_code == 409


def test_saving_over_a_built_in_name_is_allowed_unless_the_admin_forbids(api, monkeypatch):
    assert api.post("/api/skills", json=editor("deep-dive")).status_code == 201
    monkeypatch.setenv("SPARKY_SKILLS_USER_OVERRIDE", "false")
    assert api.post("/api/skills", json=editor("solve-problem")).status_code == 409


def test_enable_disable_own_and_built_in_skills(api):
    save_and_enable(api)
    mine = [i for i in api.get("/api/skills").json() if i["name"] == "my-skill"][0]
    assert mine["enabled"] and mine["in_prompt"]
    r = api.patch("/api/skills/built-in/deep-dive", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    api.as_user(BOB)
    assert [i for i in api.get("/api/skills").json() if i["name"] == "deep-dive"][0]["enabled"] is True
    api.as_user(ALICE)
    assert api.patch("/api/skills/user/my-skill", json={"enabled": False}).json()["enabled"] is False


def test_allow_unattended_is_for_own_skills(api):
    save_and_enable(api)
    r = api.patch("/api/skills/user/my-skill", json={"allow_unattended": True})
    assert r.status_code == 200 and r.json()["allow_unattended"] is True
    assert api.patch("/api/skills/built-in/deep-dive", json={"allow_unattended": True}).status_code == 422


def test_enabled_cap_is_409(api, monkeypatch):
    monkeypatch.setenv("SPARKY_SKILLS_MAX", "1")
    save_and_enable(api, "one")
    api.post("/api/skills", json=editor("two"))
    r = api.patch("/api/skills/user/two", json={"enabled": True})
    assert r.status_code == 409 and "at most 1" in r.json()["detail"]


def test_edit_with_skill_md_or_fields_and_supporting_files(api):
    save_and_enable(api, files={"notes.md": "old notes", "extra.md": "extra"})
    new_md = skill_md("my-skill", "Edited. Use when edited.").decode().replace("Instructions", "Changed")
    r = api.put("/api/skills/user/my-skill", json={"skill_md": new_md, "files": {"notes.md": "new notes", "extra.md": None}})
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["description"] == "Edited. Use when edited."
    assert "Changed" in r.json()["skill_md"] and [f["path"] for f in r.json()["file_list"]] == ["SKILL.md", "notes.md"]
    assert api.get("/api/skills/user/my-skill/files/notes.md").text == "new notes"
    r = api.put("/api/skills/user/my-skill", json={"description": "Via fields. Use via fields.", "body": "# New body"})
    assert r.status_code == 200 and r.json()["version"] == 3 and r.json()["skill_md"].rstrip().endswith("# New body")
    assert r.json()["enabled"] is True  # editing does not change the switch


def test_edit_cannot_rename_or_break_the_skill(api):
    save_and_enable(api)
    bad = skill_md("other-name").decode()
    assert api.put("/api/skills/user/my-skill", json={"skill_md": bad}).status_code == 422
    assert api.put("/api/skills/user/my-skill", json={"skill_md": "no frontmatter"}).status_code == 422
    assert api.put("/api/skills/user/my-skill", json={"files": {"../x": "y"}}).status_code == 422
    assert api.put("/api/skills/user/my-skill", json={"files": {"SKILL.md": "y"}}).status_code == 422


def test_delete_own_skill(api):
    save_and_enable(api)
    assert api.delete("/api/skills/user/my-skill").json() == {"deleted": True, "name": "my-skill"}
    assert api.get("/api/skills/user/my-skill").status_code == 404
    assert api.delete("/api/skills/user/my-skill").status_code == 404
    assert api.delete("/api/skills/built-in/deep-dive").status_code in (404, 405)


# -- ownership: every route, as another user ---------------------------------------------------


def test_other_users_get_404_on_every_route_for_a_skill_they_do_not_own(api, store):
    save_and_enable(api, "private-skill", files={"secret.md": "secret text"})
    api.as_user(BOB)
    assert "private-skill" not in [i["name"] for i in api.get("/api/skills").json()]
    for r in (
        api.get("/api/skills/user/private-skill"),
        api.get("/api/skills/user/private-skill/files/SKILL.md"),
        api.get("/api/skills/user/private-skill/files/secret.md"),
        api.put("/api/skills/user/private-skill", json={"skill_md": skill_md("private-skill").decode()}),
        api.patch("/api/skills/user/private-skill", json={"enabled": False}),
        api.patch("/api/skills/user/private-skill", json={"allow_unattended": True}),
        api.delete("/api/skills/user/private-skill"),
    ):
        assert r.status_code == 404, (r.request.method, r.request.url)
    # nothing of alice's changed
    row = [r for r in store.rows.items() if r[0] == ("alice", "private-skill")][0][1]
    assert row["enabled"] is True and row["version"] == 1 and "secret.md" in row["files"]
    # bob can have his own skill with the same name; the two do not interfere
    assert api.post("/api/skills", json=editor("private-skill", description="Bobs. Use bobs.")).status_code == 201
    assert api.get("/api/skills/user/private-skill").json()["description"] == "Bobs. Use bobs."
    api.as_user(ALICE)
    assert api.get("/api/skills/user/private-skill").json()["description"] == "Mine. Use when asked."


def test_disabling_a_built_in_skill_does_not_touch_other_users(api, prefs):
    api.patch("/api/skills/built-in/deep-dive", json={"enabled": False})
    assert prefs.disabled == {"alice": {"built-in/deep-dive"}}
