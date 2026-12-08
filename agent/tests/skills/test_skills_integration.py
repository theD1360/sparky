"""The skill store and the HTTP API on real Postgres (migration 025 included)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from conftest import skill_md
from fastapi.testclient import TestClient

from sparky.skills import spec
from sparky.skills.backends import UserSkillsBackend
from sparky.skills.service import SkillsService
from sparky.skills.store import SkillNameTaken, SkillStore

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"


@pytest.fixture(scope="session")
def migrated_db_url():
    db_name = urlparse(TEST_DB_URL).path.lstrip("/").split("/")[0]
    if db_name == "sparky_db" or "test" not in db_name.lower():
        pytest.fail(f"refusing to run integration tests against {db_name!r}")
    from alembic import command
    from alembic.config import Config

    db_dir = Path(__file__).resolve().parents[2] / "src" / "database"
    cfg = Config(str(db_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(db_dir / "migrations"))
    previous = os.environ.get("SPARKY_DB_URL")
    os.environ["SPARKY_DB_URL"] = TEST_DB_URL
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("SPARKY_DB_URL", None)
        else:
            os.environ["SPARKY_DB_URL"] = previous
    return TEST_DB_URL


@pytest_asyncio.fixture
async def db_manager(migrated_db_url):
    from sqlalchemy import text

    from database.database import DatabaseManager

    manager = DatabaseManager(db_url=migrated_db_url)
    await manager.connect()
    async with manager.get_session() as session:
        await session.execute(text("TRUNCATE user_skills CASCADE"))
    try:
        yield manager
    finally:
        await manager.close()


@pytest.fixture
def pg_store(db_manager):
    return SkillStore(db_manager)


def pkg(name, desc="Mine. Use when asked.", files=None):
    return spec.package_from_editor(name, desc, f"# {name}\nBody.", files=files)


async def put(store, user, name, **kw):
    p = pkg(name, **kw)
    await store.create_skill(user, name=p.name, description=p.description, files=p.files, source="editor")
    return p


async def test_create_list_get_and_isolation(pg_store):
    await put(pg_store, ALICE, "mine", files={"ref/a.md": "aaa"})
    await put(pg_store, BOB, "mine", desc="Bobs. Use bobs.")  # same name, other user
    mine = await pg_store.list_skills(ALICE)
    assert [(r["name"], r["enabled"], r["files"], r["version"]) for r in mine] == [("mine", False, 2, 1)]
    assert mine[0]["description"] == "Mine. Use when asked."
    assert (await pg_store.list_skills(BOB))[0]["description"] == "Bobs. Use bobs."
    assert await pg_store.get_skill(BOB, "nope") is None
    assert [f["path"] for f in await pg_store.list_files(ALICE, "mine")] == ["SKILL.md", "ref/a.md"]
    assert await pg_store.list_files(ALICE, "other") is None
    assert await pg_store.get_file(ALICE, "mine", "ref/a.md") == b"aaa"
    assert await pg_store.get_file(BOB, "mine", "ref/a.md") is None
    with pytest.raises(SkillNameTaken):
        await put(pg_store, ALICE, "mine")


async def test_writes_only_touch_the_owners_rows(pg_store):
    await put(pg_store, ALICE, "mine")
    assert not await pg_store.set_flags(BOB, "mine", enabled=True)
    assert not await pg_store.replace_skill(BOB, "mine", description="x", files={"SKILL.md": b"x"})
    assert not await pg_store.delete_skill(BOB, "mine")
    assert (await pg_store.get_skill(ALICE, "mine"))["enabled"] is False
    assert await pg_store.set_flags(ALICE, "mine", enabled=True, allow_unattended=True)
    row = await pg_store.get_skill(ALICE, "mine")
    assert row["enabled"] and row["allow_unattended"]
    assert await pg_store.count_enabled(ALICE) == 1 and await pg_store.count_enabled(BOB) == 0


async def test_replace_bumps_version_and_swaps_files(pg_store):
    await put(pg_store, ALICE, "mine", files={"old.md": "old"})
    new = pkg("mine", "Changed. Use changed.", files={"new.md": "new"})
    assert await pg_store.replace_skill(ALICE, "mine", description=new.description, files=new.files)
    row = await pg_store.get_skill(ALICE, "mine")
    assert row["version"] == 2 and row["description"] == "Changed. Use changed." and row["files"] == 2
    assert await pg_store.get_file(ALICE, "mine", "old.md") is None
    assert await pg_store.get_file(ALICE, "mine", "new.md") == b"new"


async def test_delete_removes_the_files_too(pg_store, db_manager):
    from sqlalchemy import text

    await put(pg_store, ALICE, "mine", files={"a.md": "a"})
    assert await pg_store.delete_skill(ALICE, "mine")
    async with db_manager.get_session() as s:
        assert (await s.execute(text("SELECT count(*) FROM user_skill_files"))).scalar() == 0


async def test_binary_content_round_trips(pg_store):
    p = spec.finish_package({"SKILL.md": skill_md("pic"), "logo.png": bytes(range(256))}, folder="pic")
    await pg_store.create_skill(ALICE, name="pic", description=p.description, files=p.files, source="upload")
    assert await pg_store.get_file(ALICE, "pic", "logo.png") == bytes(range(256))


async def test_user_skills_backend_on_postgres(pg_store):
    await put(pg_store, ALICE, "on", files={"ref/a.md": "needle"})
    await put(pg_store, ALICE, "off")
    await put(pg_store, BOB, "bobs")
    await pg_store.set_flags(ALICE, "on", enabled=True)
    await pg_store.set_flags(BOB, "bobs", enabled=True)
    be = UserSkillsBackend(pg_store, ALICE)
    assert [e["path"] for e in (await be.als("/")).entries] == ["/on/"]
    assert (await be.aread("/bobs/SKILL.md")).error
    assert [m["path"] for m in (await be.agrep("needle", "/", None)).matches] == ["/on/ref/a.md"]


async def test_the_http_api_on_postgres(pg_store, tmp_path, monkeypatch):
    from middleware.auth_middleware import get_current_user
    from servers.chat import app
    from servers.chat.routes import skills as routes

    class Prefs:
        def __init__(self):
            self.d = {}

        async def get_disabled(self, u):
            return set(self.d.get(u, ()))

        async def set_disabled(self, u, keys):
            self.d[u] = set(keys)

    svc = SkillsService(pg_store, Prefs(), dirs={"built-in": tmp_path / "b", "server": tmp_path / "s"})

    async def _service():
        return svc

    monkeypatch.setattr(routes, "_service", _service)
    current = {"u": SimpleNamespace(id=ALICE, is_active=True)}
    app.dependency_overrides[get_current_user] = lambda: current["u"]
    try:
        client = TestClient(app)
        body = {"name": "pg-skill", "description": "Postgres. Use on pg.", "body": "# hi", "files": {"a.md": "a"}}
        assert client.post("/api/skills", json=body).status_code == 201
        assert client.patch("/api/skills/user/pg-skill", json={"enabled": True}).json()["enabled"] is True
        got = client.get("/api/skills/user/pg-skill").json()
        assert got["version"] == 1 and {f["path"] for f in got["file_list"]} == {"SKILL.md", "a.md"}
        assert client.put("/api/skills/user/pg-skill", json={"files": {"a.md": None}}).json()["version"] == 2
        current["u"] = SimpleNamespace(id=BOB, is_active=True)
        assert client.get("/api/skills/user/pg-skill").status_code == 404
        assert client.delete("/api/skills/user/pg-skill").status_code == 404
        current["u"] = SimpleNamespace(id=ALICE, is_active=True)
        assert client.delete("/api/skills/user/pg-skill").status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_update_from_a_url_records_the_source_and_switches_the_skill_off(pg_store):
    await put(pg_store, ALICE, "mine")
    await pg_store.set_flags(ALICE, "mine", enabled=True)
    new = pkg("mine", "Changed. Use changed.")
    assert await pg_store.replace_skill(ALICE, "mine", description=new.description, files=new.files)
    row = await pg_store.get_skill(ALICE, "mine")
    assert row["enabled"] is True and row["source_ref"] == ""  # a plain edit changes neither
    assert await pg_store.replace_skill(
        ALICE, "mine", description=new.description, files=new.files, source_ref="https://x/y@abc", disable=True
    )
    row = await pg_store.get_skill(ALICE, "mine")
    assert row["enabled"] is False and row["source_ref"] == "https://x/y@abc" and row["version"] == 3


async def test_scheduled_loading_only_returns_allowed_skills(pg_store):
    await put(pg_store, ALICE, "a")
    await put(pg_store, ALICE, "b")
    await pg_store.set_flags(ALICE, "a", enabled=True, allow_unattended=True)
    await pg_store.set_flags(ALICE, "b", enabled=True)
    assert set(await pg_store.load_enabled(ALICE)) == {"a", "b"}
    assert set(await pg_store.load_enabled(ALICE, unattended=True)) == {"a"}


async def test_server_settings_round_trip_and_migration_026(db_manager):
    from sqlalchemy import text

    from sparky.skills.store import ServerSettings

    settings = ServerSettings(db_manager)
    async with db_manager.get_session() as s:
        await s.execute(text("DELETE FROM server_settings"))
    assert await settings.get_disabled_skills() == set()
    await settings.set_disabled_skills({"built-in/deep-dive", "server/x"}, "admin-1")
    assert await settings.get_disabled_skills() == {"built-in/deep-dive", "server/x"}
    await settings.set_disabled_skills({"server/x"}, "admin-2")  # an update, not a second row
    assert await settings.get_disabled_skills() == {"server/x"}
    async with db_manager.get_session() as s:
        rows = (await s.execute(text("SELECT key, updated_by FROM server_settings"))).all()
    assert [tuple(r) for r in rows] == [("skills.disabled", "admin-2")]
    await settings.set("other", {"a": 1})
    assert await settings.get("other") == {"a": 1} and await settings.get("missing", 7) == 7
