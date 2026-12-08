"""Team skills and team MCP servers (real Postgres): precedence, visibility, write-only secrets,
the URL guard, tool reloads on membership changes and resource events.

Lives next to the MCP tests to reuse their migrated-database fixtures (``db``, ``make_user``).
Team documents are covered in tests/knowledge_graph/test_team_documents_integration.py.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def api(db, monkeypatch):
    from database.auth_models import User
    from middleware.auth_middleware import get_current_user
    from servers.chat.chat_server import app
    from servers.chat.mcp import store
    from sparky.skills import service as skills_service

    monkeypatch.setattr(skills_service, "_service", None)  # rebuilt over this test's manager
    state = {"id": None}

    async def _current():
        async with store.session() as s:
            return (await s.execute(select(User).where(User.id == state["id"]))).scalar_one()

    app.dependency_overrides[get_current_user] = _current
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        client.act_as = lambda user_id: state.update(id=user_id)
        yield client
    app.dependency_overrides.pop(get_current_user, None)
    monkeypatch.setattr(skills_service, "_service", None)


@pytest_asyncio.fixture(autouse=True)
async def clean(db):
    yield
    async with db.get_session() as s:
        await s.execute(text("DELETE FROM teams"))
        await s.execute(text("DELETE FROM roles WHERE builtin = false AND name LIKE 'ts-%'"))
        await s.execute(text("DELETE FROM document_collections"))


@pytest.fixture(autouse=True)
def catalog_bumps(monkeypatch):
    """No Redis in these tests: record which users' per-turn document catalog was retired."""
    bumped: list = []
    monkeypatch.setattr("knowledge_graph.document_catalog.invalidate_catalog", lambda uid, *a, **k: bumped.append(uid) or True)
    return bumped


@pytest.fixture
def events(monkeypatch):
    seen: list = []

    async def record(resource, action, *, id=None, user_id=None, scope="user"):
        seen.append((resource, action, user_id, scope))

    monkeypatch.setattr("services.team_events.emit_resource_event", record)
    return seen


async def _role_id(db, name, scope="team"):
    async with db.get_session() as s:
        return (await s.execute(text("SELECT id FROM roles WHERE scope=:s AND name=:n"), {"s": scope, "n": name})).scalar_one()


async def _team(api, owner, name="Alpha"):
    api.act_as(owner)
    r = await api.post("/api/teams", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


async def _join(db, team_id, user_id, role="member"):
    from services import teams as ts

    async with db.get_session() as s:
        assert await ts.add_member(s, team_id, user_id, await _role_id(db, role))


def _editor(name, description="Does a thing", body="Step one."):
    return {"name": name, "description": description, "body": body}


# -- skills --------------------------------------------------------------------------------------


async def test_team_skill_is_managed_with_the_permission_and_read_by_members(api, make_user, db, events):
    owner, member, outsider = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(db, team["id"], member)
    base = f"/api/teams/{team['id']}/skills"
    api.act_as(member)  # the default member role holds documents.write only
    assert (await api.post(base, json=_editor("deploy"))).status_code == 403
    api.act_as(owner)
    created = await api.post(base, json=_editor("deploy"))
    assert created.status_code == 201 and created.json()["enabled"] is False  # reviewed before use
    assert (await api.post(base, json=_editor("deploy"))).status_code == 409
    assert (await api.patch(f"{base}/deploy", json={"enabled": True})).json()["enabled"] is True
    api.act_as(member)
    assert [s["name"] for s in (await api.get(base)).json()] == ["deploy"]
    detail = (await api.get(f"{base}/deploy")).json()
    assert "Step one." in detail["skill_md"]
    assert (await api.get(f"{base}/deploy/files/SKILL.md")).status_code == 200
    assert (await api.patch(f"{base}/deploy", json={"enabled": False})).status_code == 403
    assert (await api.delete(f"{base}/deploy")).status_code == 403
    api.act_as(outsider)
    assert (await api.get(base)).status_code == 404
    # members were told; the outsider was not
    told = {u for r, a, u, sc in events if r == "team_skill" and sc == "user"}
    assert told == {owner, member}


async def _service(db, tmp_path, server=(), builtin=()):
    from sparky.skills import spec
    from sparky.skills.service import BUILT_IN, SERVER, SkillsService
    from sparky.skills.store import SkillStore
    from sparky.skills.team_store import TeamSkillStore

    dirs = {BUILT_IN: tmp_path / "builtin", SERVER: tmp_path / "server"}
    for source, names in ((SERVER, server), (BUILT_IN, builtin)):
        for n in names:
            d = dirs[source] / n
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {n}\ndescription: from {source}\n---\nbody\n")

    class Prefs:
        async def get_disabled(self, user_id):
            return set()

    return SkillsService(SkillStore(db), Prefs(), dirs=dirs, team_store=TeamSkillStore(db)), spec


async def _team_skill(svc, spec, team_id, name, enabled=True, desc="team"):
    await svc.team_create(team_id, spec.package_from_editor(name, desc, "team body"))
    await svc.team_set_flags(team_id, name, enabled=enabled)


async def test_precedence_user_over_team_over_server(db, make_user, api, tmp_path):
    svc, spec = await _service(db, tmp_path, server=["shared", "srv-only"])
    owner = await make_user()
    team = await _team(api, owner)
    await _team_skill(svc, spec, team["id"], "shared")
    await _team_skill(svc, spec, team["id"], "team-only")
    assert await svc.effective_names(owner) == {"shared": "team", "srv-only": "server", "team-only": "team"}
    # the user's own skill wins over both
    await svc.create(owner, spec.package_from_editor("shared", "mine", "my body"))
    await svc.set_enabled(owner, "user", "shared", True)
    assert (await svc.effective_names(owner))["shared"] == "user"
    entries = {(e["source"], e["name"]): e for e in await svc.list_for_user(owner)}
    assert entries[("team", "shared")]["overridden_by"] == "user"
    assert entries[("server", "shared")]["overridden_by"] == "user"
    assert entries[("user", "shared")]["overridden_by"] is None and entries[("user", "shared")]["in_prompt"]
    # a disabled team skill does not replace the server's
    await svc.team_set_flags(team["id"], "team-only", enabled=False)
    assert "team-only" not in await svc.effective_names(owner)
    # hidden names: the team backend serves what is not replaced for this user
    vis = await svc.visibility(owner)
    assert "team-only" in vis.hidden["team"] and "shared" not in vis.hidden["team"]


async def test_team_skills_reach_members_only_and_follow_membership(db, make_user, api, tmp_path):
    svc, spec = await _service(db, tmp_path)
    owner, member, outsider = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(db, team["id"], member)
    await _team_skill(svc, spec, team["id"], "runbook")
    assert await svc.effective_names(member) == {"runbook": "team"}
    assert await svc.effective_names(outsider) == {}
    loaded = await svc.team_store.load_enabled(member)
    assert set(loaded) == {"runbook"} and b"team body" in loaded["runbook"]["files"]["SKILL.md"]
    assert await svc.team_store.load_enabled(outsider) == {}
    async with db.get_session() as s:
        await s.execute(text("DELETE FROM team_members WHERE user_id = :u"), {"u": member})
    svc.invalidate()
    assert await svc.effective_names(member) == {}  # removed: the skill is gone with the next turn
    assert await svc.team_store.load_enabled(member) == {}


async def test_two_teams_with_the_same_skill_resolve_alphabetically_and_show_the_conflict(db, make_user, api, tmp_path):
    svc, spec = await _service(db, tmp_path)
    user = await make_user()
    beta = await _team(api, user, "Beta")  # created first, but "Alpha" sorts first
    alpha = await _team(api, user, "Alpha")
    await _team_skill(svc, spec, beta["id"], "dup", desc="from beta")
    await _team_skill(svc, spec, alpha["id"], "dup", desc="from alpha")
    entries = {e["team_name"]: e for e in await svc.list_for_user(user) if e["name"] == "dup"}
    assert entries["Alpha"]["in_prompt"] and entries["Alpha"]["conflict_with"] is None
    assert not entries["Beta"]["in_prompt"] and entries["Beta"]["conflict_with"] == "Alpha"
    loaded = await svc.team_store.load_enabled(user)
    assert loaded["dup"]["team"] == "Alpha"
    # deterministic: the same on every call, whatever the creation order
    for _ in range(3):
        assert (await svc.team_store.load_enabled(user))["dup"]["team"] == "Alpha"
    # if Alpha's copy is switched off, Beta's takes over
    await svc.team_set_flags(alpha["id"], "dup", enabled=False)
    assert (await svc.team_store.load_enabled(user))["dup"]["team"] == "Beta"
    assert await svc.effective_names(user) == {"dup": "team"}


async def test_slash_command_lookup_uses_the_same_rule(db, make_user, api, tmp_path, monkeypatch):
    from sparky.middleware.message_middlewares import CommandPromptMiddleware as cls
    from sparky.skills import service as skills_service

    svc, spec = await _service(db, tmp_path, server=["deep-dive"])
    owner, outsider = await make_user(), await make_user()
    team = await _team(api, owner)
    await _team_skill(svc, spec, team["id"], "release-notes")
    monkeypatch.setattr(skills_service, "get_service", lambda: svc)

    def ctx(user):
        return SimpleNamespace(bot_instance=SimpleNamespace(_context_user_id=lambda: user))

    assert await cls._skill_for_command(ctx(owner), "release_notes") == "release-notes"
    assert await cls._skill_for_command(ctx(outsider), "release_notes") is None
    assert await cls._skill_for_command(ctx(owner), "deep_dive") == "deep-dive"


# -- MCP servers -----------------------------------------------------------------------------------

SECRET, HEADER = "tok-SUPERSECRET-12345", "hdr-SECRETVALUE-67890"


def _server_body(name="search", url="https://mcp.example.com/mcp", **kw):
    return {"name": name, "url": url, "bearerToken": SECRET, "headers": {"X-Api-Key": HEADER}, **kw}


async def test_team_mcp_server_secrets_are_write_only_and_the_url_guard_applies(api, make_user, db, public_dns, events):
    owner, member = await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(db, team["id"], member)
    base = f"/api/teams/{team['id']}/mcp/servers"
    api.act_as(member)
    assert (await api.post(base, json=_server_body())).status_code == 403
    api.act_as(owner)
    # internal addresses are refused like personal servers
    for bad in ("http://127.0.0.1:8080/mcp", "http://169.254.169.254/latest", "http://localhost/mcp"):
        assert (await api.post(base, json=_server_body(url=bad))).status_code == 400, bad
    from services import team_mcp

    # stdio is not part of the body at all: a command is dropped, never stored
    assert (await api.post(base, json={"name": "x", "command": "npx", "url": "https://mcp.example.com/mcp"})).status_code == 201
    assert "command" not in (await team_mcp.get_raw(team["id"], "x"))["definition"]
    assert (await api.delete(f"{base}/x")).status_code == 200
    created = await api.post(base, json=_server_body())
    assert created.status_code == 201, created.text
    assert (await api.post(base, json=_server_body())).status_code == 409
    assert (await api.post(base, json=_server_body(name="bad name!"))).status_code == 400

    def never_leaks(resp):
        assert SECRET not in resp.text and HEADER not in resp.text and SECRET[-4:] not in resp.text
        return resp.json()

    never_leaks(created)
    manager_view = never_leaks(await api.get(base))["servers"][0]
    assert manager_view["bearerToken"] == "***" and manager_view["headers"] == {"X-Api-Key": "***"}
    assert manager_view["has_bearer_token"] is True
    api.act_as(member)
    member_view = never_leaks(await api.get(base))["servers"][0]  # masked for everyone
    assert member_view == manager_view
    # updating with the masked values keeps the stored secrets; "" removes the token
    api.act_as(owner)
    upd = await api.put(f"{base}/search", json={"url": "https://mcp.example.com/v2", "bearerToken": "***", "headers": {"X-Api-Key": "***"}})
    assert upd.status_code == 200
    never_leaks(upd)
    stored = (await team_mcp.get_raw(team["id"], "search"))["definition"]
    assert stored["bearerToken"] == SECRET and stored["headers"] == {"X-Api-Key": HEADER} and stored["url"].endswith("/v2")
    # a stored secret never follows the entry to another server
    moved = await api.put(f"{base}/search", json={"url": "https://other.example.org/mcp", "bearerToken": "***"})
    assert moved.status_code == 400
    assert (await api.put(f"{base}/search", json={"url": "https://mcp.example.com/v2", "bearerToken": ""})).status_code == 200
    assert "bearerToken" not in (await team_mcp.get_raw(team["id"], "search"))["definition"]
    assert (await api.delete(f"{base}/search")).status_code == 200
    assert (await api.get(base)).json()["servers"] == []
    assert {u for r, a, u, sc in events if r == "team_mcp_server" and sc == "user"} == {owner, member}


async def test_team_mcp_server_is_loaded_for_current_members_only_and_namespaced(api, make_user, db, public_dns):
    from services import team_mcp
    from servers.chat.chat_server import ConnectionManager

    owner, member, outsider = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner, "Platform Team")
    await _join(db, team["id"], member)
    api.act_as(owner)
    assert (await api.post(f"/api/teams/{team['id']}/mcp/servers", json=_server_body())).status_code == 201
    name = f"team:{team['slug']}:search"
    assert set(await team_mcp.servers_for_user(member)) == {name}
    assert await team_mcp.servers_for_user(outsider) == {}
    listed = await team_mcp.listing_for_user(member)
    assert listed[0]["team_name"] == "Platform Team" and SECRET not in json.dumps(listed)
    # what the toolchain loader receives (secrets included, for the connection itself)
    import os

    os.environ.setdefault("SPARKY_DB_URL", db.db_url if hasattr(db, "db_url") else os.environ.get("SPARKY_TEST_DB_URL", ""))
    extras = await ConnectionManager._get_user_mcp_extras(SimpleNamespace(), member)
    assert name in extras and extras[name]["bearerToken"] == SECRET
    assert name not in await ConnectionManager._get_user_mcp_extras(SimpleNamespace(), outsider)
    # a personal server cannot use the team namespace, and an entry that did is not loaded
    from servers.chat.routes.user import create_user_mcp_server_impl

    with pytest.raises(Exception) as exc:
        await create_user_mcp_server_impl(member, {"name": name, "url": "https://x.example.com/mcp"})
    assert "reserved" in str(getattr(exc.value, "detail", exc.value))
    async with db.get_session() as s:  # removed from the team: gone at the next load
        await s.execute(text("DELETE FROM team_members WHERE user_id = :u"), {"u": member})
    assert await team_mcp.servers_for_user(member) == {}


async def test_tools_reload_for_affected_users_on_membership_changes(api, make_user, db, public_dns, monkeypatch):
    from servers.chat import chat_server
    from services import team_sync

    owner, joiner, bystander = await make_user(), await make_user(), await make_user()
    reloaded: list = []

    class FakeManager:
        langchain_toolchains = {owner: object(), joiner: object(), bystander: object()}
        tools_initialized = {}

        async def reload_tools_if_loaded(self, ids):
            reloaded.append(set(ids))

    monkeypatch.setattr(chat_server, "_connection_manager", FakeManager())
    team = await _team(api, owner)
    # no MCP servers yet: joining changes no tools, nothing is rebuilt
    member_role = await _role_id(db, "member")
    api.act_as(owner)
    assert (await api.post(f"/api/teams/{team['id']}/members", json={"user": f"{joiner}", "role_id": member_role})).status_code in (201, 404)
    async with db.get_session() as s:
        uname = (await s.execute(text("SELECT username FROM users WHERE id = :u"), {"u": joiner})).scalar_one()
    r = await api.post(f"/api/teams/{team['id']}/members", json={"user": uname, "role_id": member_role})
    assert r.status_code == 201, r.text
    await team_sync.wait_for_reloads()
    assert reloaded == []
    # with a team server, join / leave / delete rebuild the affected user's tools
    assert (await api.post(f"/api/teams/{team['id']}/mcp/servers", json=_server_body())).status_code == 201
    await team_sync.wait_for_reloads()
    assert reloaded[-1] == {owner, joiner}  # a change to the server reloads every member
    reloaded.clear()
    assert (await api.delete(f"/api/teams/{team['id']}/members/{joiner}")).status_code == 200
    await team_sync.wait_for_reloads()
    assert reloaded == [{joiner}]
    reloaded.clear()
    await _join(db, team["id"], joiner)
    await team_sync.membership_changed(team["id"], [joiner])
    await team_sync.wait_for_reloads()
    assert reloaded == [{joiner}]
    reloaded.clear()
    assert (await api.delete(f"/api/teams/{team['id']}")).status_code == 200
    await team_sync.wait_for_reloads()
    assert reloaded == [{owner, joiner}] and bystander not in reloaded[0]


async def test_membership_changes_retire_the_document_catalog_of_the_affected_user(api, make_user, db, catalog_bumps):
    owner, joiner = await make_user(), await make_user()
    team = await _team(api, owner)
    async with db.get_session() as s:
        uname = (await s.execute(text("SELECT username FROM users WHERE id = :u"), {"u": joiner})).scalar_one()
    api.act_as(owner)
    catalog_bumps.clear()
    r = await api.post(f"/api/teams/{team['id']}/members", json={"user": uname, "role_id": await _role_id(db, "member")})
    assert r.status_code == 201 and joiner in catalog_bumps
    catalog_bumps.clear()
    assert (await api.delete(f"/api/teams/{team['id']}/members/{joiner}")).status_code == 200
    assert joiner in catalog_bumps


async def test_team_delete_removes_its_skills_servers_and_collections(api, make_user, db, public_dns):
    owner = await make_user()
    team = await _team(api, owner)
    api.act_as(owner)
    assert (await api.post(f"/api/teams/{team['id']}/skills", json=_editor("s1"))).status_code == 201
    assert (await api.post(f"/api/teams/{team['id']}/mcp/servers", json=_server_body())).status_code == 201
    from knowledge_graph.store import KGStore

    store = KGStore(db)
    await store.create_collection(owner, "Docs", team_id=team["id"])
    summary = (await api.get(f"/api/teams/{team['id']}/sharing")).json()
    assert summary == {"collections": 1, "documents": 0, "skills": 1, "mcp_servers": 1}
    assert (await api.delete(f"/api/teams/{team['id']}")).status_code == 200
    async with db.get_session() as s:
        for table in ("team_skills", "team_mcp_servers", "document_collections"):
            assert (await s.execute(text(f"SELECT count(*) FROM {table} WHERE team_id = :t"), {"t": team["id"]})).scalar() == 0


async def test_collection_events_reach_members_only(api, make_user, db, events):
    owner, member, outsider = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(db, team["id"], member)
    from services.team_events import TEAM_COLLECTION, announce_team_resource

    await announce_team_resource(TEAM_COLLECTION, "updated", team["id"], id="c1")
    users = {u for r, a, u, sc in events if r == "team_collection" and sc == "user"}
    assert users == {owner, member} and outsider not in users
    assert ("team_collection", "updated", None, "admin") in events
