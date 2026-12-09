"""The audit log (real Postgres): one event per kind of mutation, atomicity, scrubbing, filters and
paging, who may read it, CSV export and retention.

Lives next to the MCP tests to reuse their migrated-database fixtures (``db``, ``make_user``).
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text

pytestmark = pytest.mark.integration

VEC = [1.0] + [0.0] * 767
PASSWORD = "Sup3r-Secret-pw-9"


@pytest_asyncio.fixture
async def api(db, monkeypatch, tmp_path):
    from database.auth_models import User
    from middleware.auth_middleware import get_current_user
    from servers.chat.chat_server import app
    from servers.chat.mcp import store
    from sparky.skills import service as skills_service

    monkeypatch.setattr(skills_service, "_service", None)
    monkeypatch.setenv("SPARKY_SKILLS_DIR", str(tmp_path / "skills"))
    state = {"id": None}

    async def _current():
        async with store.session() as s:
            return (await s.execute(select(User).where(User.id == state["id"]))).scalar_one()

    async def embed(title, body):
        return VEC

    monkeypatch.setattr("servers.chat.routes.team_knowledge._embed", embed)
    app.dependency_overrides[get_current_user] = _current
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        client.act_as = lambda user_id: state.update(id=user_id)
        yield client
    app.dependency_overrides.pop(get_current_user, None)
    monkeypatch.setattr(skills_service, "_service", None)


@pytest_asyncio.fixture(autouse=True)
async def clean(db):
    from services import audit

    audit._last_purge = 0.0
    yield
    async with db.get_session() as s:
        await s.execute(text("DELETE FROM audit_events"))
        await s.execute(text("DELETE FROM invites"))
        await s.execute(text("DELETE FROM teams"))
        await s.execute(text("DELETE FROM kg_nodes WHERE node_type = 'team_note'"))
        await s.execute(text("DELETE FROM document_collections"))
        await s.execute(
            text("DELETE FROM server_settings WHERE key IN ('registration_mode','team_creation','audit_retention_days')")
        )
        await s.execute(text("DELETE FROM users WHERE email LIKE '%@audit.example.com'"))
        await s.execute(text("DELETE FROM roles WHERE builtin = false AND name LIKE 'au-%'"))
        await s.execute(text("DELETE FROM mcp_audit WHERE tool LIKE 'au_%'"))


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No Redis and no live toolchains in these tests."""
    monkeypatch.setattr("knowledge_graph.document_catalog.invalidate_catalog", lambda *a, **k: True)
    monkeypatch.setattr("servers.chat.routes.admin._reload_all_toolchains", AsyncMock(return_value=0))


async def _events(db, **where):
    clauses = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    async with db.get_session() as s:
        rows = (
            await s.execute(text(f"SELECT * FROM audit_events WHERE {clauses} ORDER BY at, id"), where)
        ).mappings().all()
    return [dict(r) for r in rows]


async def _actions(db):
    return [e["action"] for e in await _events(db)]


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


async def _insert(db, **kw):
    from database.auth_models import AuditEvent
    from services.audit import scrub

    kw["details"] = scrub(kw.get("details"))
    row = dict(id=str(uuid.uuid4()), at=datetime.now(timezone.utc), action="x.y", actor_id=None, actor_name=None)
    row.update(kw)
    async with db.get_session() as s:
        s.add(AuditEvent(**row))
    return row["id"]


def _site_role(name, perms):
    return {"name": name, "scope": "site", "permissions": perms}


# -- one event per kind of mutation ----------------------------------------------------------------


async def _user_create(c):
    r = await c.api.post("/api/admin/users", json={"username": "au_new", "email": "au_new@audit.example.com", "password": PASSWORD})
    assert r.status_code == 201, r.text
    return ["user.create"]


async def _user_update_and_deactivate(c):
    target = await c.make_user()
    r = await c.api.put(f"/api/admin/users/{target}", json={"password": PASSWORD + "x", "is_active": False})
    assert r.status_code == 200, r.text
    return ["user.update", "user.deactivate"]


async def _user_activate(c):
    target = await c.make_user()
    await c.api.put(f"/api/admin/users/{target}", json={"is_active": False})
    assert (await c.api.put(f"/api/admin/users/{target}", json={"is_active": True})).status_code == 200
    return ["user.deactivate", "user.activate"]


async def _user_roles(c):
    target = await c.make_user()
    base = f"/api/admin/users/{target}/roles"
    assert (await c.api.put(base, json={"roles": ["user", "admin"]})).status_code == 200
    assert (await c.api.delete(f"{base}/admin")).status_code == 200
    assert (await c.api.post(base, json={"role": "admin"})).status_code == 201
    return ["user.roles.set", "user.roles.remove", "user.roles.add"]


async def _user_delete(c):
    target = await c.make_user()
    assert (await c.api.delete(f"/api/admin/users/{target}")).status_code == 200
    return ["user.delete"]


async def _role_crud(c):
    r = await c.api.post("/api/admin/roles", json=_site_role("au-reader", ["users.view"]))
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert (await c.api.patch(f"/api/admin/roles/{rid}", json={"permissions": ["users.view", "system.view"]})).status_code == 200
    assert (await c.api.delete(f"/api/admin/roles/{rid}")).status_code == 200
    return ["role.create", "role.update", "role.delete"]


async def _team_lifecycle(c):
    team = await _team(c.api, c.admin)
    assert (await c.api.patch(f"/api/teams/{team['id']}", json={"name": "Renamed"})).status_code == 200
    assert (await c.api.delete(f"/api/teams/{team['id']}")).status_code == 200
    return ["team.create", "team.rename", "team.delete"]


async def _team_members(c):
    team = await _team(c.api, c.admin)
    other, leaver = await c.make_user(), await c.make_user()
    base = f"/api/teams/{team['id']}/members"
    for u in (other, leaver):
        name = (await c.db_user(u))["username"]
        assert (await c.api.post(base, json={"user": name})).status_code == 201
    assert (await c.api.patch(f"{base}/{other}", json={"role_id": await _role_id(c.db, "admin")})).status_code == 200
    assert (await c.api.delete(f"{base}/{other}")).status_code == 200
    c.api.act_as(leaver)
    assert (await c.api.delete(f"{base}/{leaver}")).status_code == 200
    return ["team.member.add", "team.member.role", "team.member.remove", "team.member.leave"]


async def _invites(c):
    team = await _team(c.api, c.admin)
    r = await c.api.post(f"/api/teams/{team['id']}/invites", json={})
    assert r.status_code == 201, r.text
    assert (await c.api.delete(f"/api/teams/{team['id']}/invites/{r.json()['id']}")).status_code == 200
    r = await c.api.post("/api/admin/invites", json={"site_role": "user"})
    assert r.status_code == 201, r.text
    assert (await c.api.delete(f"/api/admin/invites/{r.json()['id']}")).status_code == 200
    return ["invite.create", "invite.revoke"]


async def _invite_redeem_accept(c):
    team = await _team(c.api, c.admin)
    token = (await c.api.post(f"/api/teams/{team['id']}/invites", json={})).json()["token"]
    joiner = await c.make_user()
    c.api.act_as(joiner)
    assert (await c.api.post(f"/api/invites/{token}/accept")).json()["joined"] is True
    return ["invite.redeem", "team.member.add"]


async def _invite_redeem_register(c):
    team = await _team(c.api, c.admin)
    token = (await c.api.post(f"/api/teams/{team['id']}/invites", json={})).json()["token"]
    r = await c.api.post(
        "/api/auth/register",
        json={"username": "au_reg", "email": "au_reg@audit.example.com", "password": PASSWORD, "invite_token": token},
    )
    assert r.status_code == 201, r.text
    return ["user.register", "invite.redeem", "team.member.add"]


async def _settings(c):
    assert (await c.api.put("/api/admin/settings", json={"registration_mode": "invite", "audit_retention_days": 90})).status_code == 200
    return ["settings.update"]


async def _env(c):
    import os

    c.monkeypatch.setenv("LOG_LEVEL", os.environ.get("LOG_LEVEL", "INFO"))
    assert (await c.api.put("/api/admin/env/LOG_LEVEL", json={"value": "WARNING"})).status_code == 200
    return ["env.update"]


async def _system_mcp(c):
    c.monkeypatch.chdir(c.tmp_path)
    (c.tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {}}))
    body = {"name": "au-files", "url": "https://mcp.example.com/mcp", "bearerToken": "tok-SECRET-1"}
    assert (await c.api.post("/api/admin/mcp/servers", json=body)).status_code == 201
    assert (await c.api.put("/api/admin/mcp/servers/au-files", json={"url": "https://mcp.example.com/v2", "bearerToken": "tok-SECRET-2"})).status_code == 200
    assert (await c.api.patch("/api/admin/mcp/servers/au-files/disabled", json={"disabled": True})).status_code == 200
    assert (await c.api.delete("/api/admin/mcp/servers/au-files")).status_code == 200
    return ["mcp.server.create", "mcp.server.update", "mcp.server.delete"]


async def _server_skills(c):
    body = {"name": "au-skill", "description": "Does a thing", "body": "Step one."}
    assert (await c.api.post("/api/admin/skills", json=body)).status_code == 201
    assert (await c.api.put("/api/admin/skills/server/au-skill", json={"body": "Step two."})).status_code == 200
    assert (await c.api.patch("/api/admin/skills/server/au-skill", json={"enabled": False})).status_code == 200
    assert (await c.api.delete("/api/admin/skills/server/au-skill")).status_code == 200
    return ["skill.create", "skill.update", "skill.disable", "skill.delete"]


async def _team_skills_and_mcp(c):
    team = await _team(c.api, c.admin)
    skills = f"/api/teams/{team['id']}/skills"
    assert (await c.api.post(skills, json={"name": "au-deploy", "description": "d", "body": "b"})).status_code == 201
    assert (await c.api.put(f"{skills}/au-deploy", json={"body": "c"})).status_code == 200
    assert (await c.api.patch(f"{skills}/au-deploy", json={"enabled": True})).status_code == 200
    assert (await c.api.delete(f"{skills}/au-deploy")).status_code == 200
    servers = f"/api/teams/{team['id']}/mcp/servers"
    body = {"name": "search", "url": "https://mcp.example.com/mcp", "bearerToken": "tok-SECRET-3", "headers": {"X-Api-Key": "hdr-SECRET-4"}}
    assert (await c.api.post(servers, json=body)).status_code == 201
    assert (await c.api.put(f"{servers}/search", json={"url": "https://mcp.example.com/v2"})).status_code == 200
    assert (await c.api.delete(f"{servers}/search")).status_code == 200
    return [
        "team.skill.create", "team.skill.update", "team.skill.enable", "team.skill.delete",
        "team.mcp.create", "team.mcp.update", "team.mcp.delete",
    ]


async def _team_collections(c):
    team = await _team(c.api, c.admin)
    r = await c.api.post("/api/documents/collections", json={"name": "Runbooks", "team_id": team["id"]})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert (await c.api.patch(f"/api/documents/collections/{cid}", json={"name": "Playbooks"})).status_code == 200
    assert (await c.api.delete(f"/api/documents/collections/{cid}")).status_code == 200
    return ["team.collection.create", "team.collection.rename", "team.collection.delete"]


async def _team_knowledge(c):
    team = await _team(c.api, c.admin)
    base = f"/api/teams/{team['id']}/knowledge"
    note = (await c.api.post(base, json={"title": "Release freeze", "text": "NOTEBODY starts Friday"})).json()
    assert (await c.api.put(f"{base}/{note['id']}", json={"text": "NOTEBODY2 starts Monday"})).status_code == 200
    assert (await c.api.delete(f"{base}/{note['id']}")).status_code == 204
    return ["team.knowledge.create", "team.knowledge.update", "team.knowledge.delete"]


async def _auth(c):
    created = (await c.api.post("/api/admin/users", json={"username": "au_login", "email": "au_login@audit.example.com", "password": PASSWORD})).json()
    assert (await c.api.post("/api/auth/login", json={"username": "au_login", "password": "wrong-password-1"})).status_code == 401
    assert (await c.api.post("/api/auth/login", json={"username": "au_login", "password": PASSWORD})).status_code == 200
    c.api.act_as(created["id"])
    assert (await c.api.post("/api/auth/logout")).status_code == 200
    assert (await c.api.post("/api/auth/forgot-password", json={"email": "au_login@audit.example.com"})).status_code == 200
    assert (await c.api.post("/api/auth/change-password", json={"current_password": PASSWORD, "new_password": PASSWORD + "2"})).status_code == 200
    return ["auth.login.failed", "auth.login", "auth.logout", "auth.password_reset.request", "user.update"]


SCENARIOS = [
    _user_create, _user_update_and_deactivate, _user_activate, _user_roles, _user_delete, _role_crud,
    _team_lifecycle, _team_members, _invites, _invite_redeem_accept, _invite_redeem_register, _settings,
    _env, _system_mcp, _server_skills, _team_skills_and_mcp, _team_collections, _team_knowledge, _auth,
]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda f: f.__name__.lstrip("_"))
async def test_every_mutation_records_an_event(scenario, api, make_user, db, public_dns, monkeypatch, tmp_path):
    admin = await make_user(roles=("user", "admin"))

    async def db_user(uid):
        async with db.get_session() as s:
            return dict((await s.execute(text("SELECT * FROM users WHERE id=:i"), {"i": uid})).mappings().one())

    api.act_as(admin)
    c = SimpleNamespace(api=api, make_user=make_user, db=db, admin=admin, db_user=db_user, monkeypatch=monkeypatch, tmp_path=tmp_path)
    expected = await scenario(c)
    actions = await _actions(db)
    for action in expected:
        assert action in actions, f"{action} not recorded; got {actions}"
    # who and what are recorded, and nothing sensitive is
    blob = json.dumps([{k: str(v) for k, v in e.items()} for e in await _events(db)])
    for secret in (PASSWORD, "tok-SECRET", "hdr-SECRET", "NOTEBODY", "wrong-password"):
        assert secret not in blob, secret
    first = (await _events(db, action=expected[0]))[0]
    if not expected[0].startswith("auth.login.failed"):
        assert first["at"] is not None and first["target_type"]


async def test_actor_target_team_and_ip_are_recorded(api, make_user, db):
    admin = await make_user("au_actor", roles=("user", "admin"))
    api.act_as(admin)
    team = await _team(api, admin, "Snapshot")
    (event,) = await _events(db, action="team.create")
    assert event["actor_id"] == admin and event["actor_name"] == "au_actor"
    assert event["target_type"] == "team" and event["target_id"] == team["id"] and event["target_name"] == "Snapshot"
    assert event["team_id"] == team["id"]
    assert event["ip"]
    # deleting the team keeps the event; the team link goes, the snapshot stays
    await api.delete(f"/api/teams/{team['id']}")
    (created,) = await _events(db, action="team.create")
    assert created["team_id"] is None and created["target_name"] == "Snapshot"
    (deleted,) = await _events(db, action="team.delete")
    assert deleted["target_id"] == team["id"] and deleted["details"]["members"] == 1


async def test_failed_login_keeps_the_username_but_never_the_password(api, make_user, db):
    r = await api.post("/api/auth/login", json={"username": "ghost-user", "password": "hunter2-hunter2"})
    assert r.status_code == 401
    (event,) = await _events(db, action="auth.login.failed")
    assert event["actor_id"] is None and event["details"] == {"username": "ghost-user"}
    assert "hunter2" not in json.dumps({k: str(v) for k, v in event.items()})


async def test_a_change_that_rolls_back_leaves_no_event(api, make_user, db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)
    real_commit = AsyncSession.commit

    async def boom(self):
        raise RuntimeError("disk full")

    monkeypatch.setattr(AsyncSession, "commit", boom)
    with pytest.raises(Exception):
        await api.put("/api/admin/settings", json={"audit_retention_days": 45})
    with pytest.raises(Exception):
        await api.post("/api/teams", json={"name": "Ghost"})
    monkeypatch.setattr(AsyncSession, "commit", real_commit)
    assert await _actions(db) == []
    async with db.get_session() as s:
        assert (await s.execute(text("SELECT count(*) FROM teams WHERE name='Ghost'"))).scalar() == 0
        assert (await s.execute(text("SELECT count(*) FROM server_settings WHERE key='audit_retention_days'"))).scalar() == 0


async def test_a_failing_audit_insert_does_not_block_the_change(api, make_user, db, monkeypatch):
    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)

    def broken(*a, **k):
        raise RuntimeError("audit down")

    monkeypatch.setattr("services.audit.build_event", broken)
    assert (await api.post("/api/teams", json={"name": "Still works"})).status_code == 201
    assert await _actions(db) == []


# -- scrubbing -------------------------------------------------------------------------------------


def test_scrub_removes_secrets_bodies_and_long_values():
    from services.audit import REDACTED, scrub

    out = scrub(
        {
            "password": "hunter2",
            "new_password": "hunter3",
            "token": "tok-abc",
            "invite_token": "inv-abc",
            "Authorization": "Bearer abcdefghij",
            "headers": {"X-Api-Key": "k"},
            "env": {"A": "b"},
            "text": "a whole note",
            "api_key": "sk-1234567890abcdefghij",
            "nested": {"client_secret": "s", "ok": "fine", "deep": {"a": {"b": {"c": "d"}}}},
            "innocent_key": "Bearer abcdefghijklmnop",
            "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
            "long": "x" * 5000,
            "fields": ["url", "headers"],
            "key": "AGENT_MODEL",
            "changed": True,
        }
    )
    blob = json.dumps(out)
    for secret in ("hunter", "tok-abc", "inv-abc", "abcdefghij", "a whole note", "sk-1234", "client_secret_value", "eyJhbGci"):
        assert secret not in blob
    assert out["password"] == out["token"] == out["nested"]["client_secret"] == REDACTED
    assert out["innocent_key"] == out["jwt"] == REDACTED
    assert out["nested"]["ok"] == "fine"
    assert out["fields"] == ["url", "headers"] and out["key"] == "AGENT_MODEL" and out["changed"] is True
    assert len(out["long"]) <= 201
    assert scrub(None) is None and scrub({}) is None


def test_scrub_caps_the_whole_payload():
    from services.audit import scrub

    out = scrub({f"k{i}": "v" * 150 for i in range(60)})
    assert len(json.dumps(out)) <= 4000


async def test_record_audit_scrubs_what_it_stores(db, make_user):
    from services.audit import record_audit

    user = await make_user("au_scrub")
    async with db.get_session() as s:
        await record_audit(
            s, (user, "au_scrub"), "test.secret", target_type="thing",
            details={"password": "hunter2", "token": "t0k3n", "body": "note body", "ok": "fine"},
        )
    (event,) = await _events(db, action="test.secret")
    assert event["details"]["ok"] == "fine"
    assert "hunter2" not in json.dumps(event["details"]) and "t0k3n" not in json.dumps(event["details"])


# -- who may read it -------------------------------------------------------------------------------


async def test_audit_view_is_required_for_the_admin_endpoints(api, make_user, db):
    plain, admin = await make_user(), await make_user(roles=("user", "admin"))
    viewer = await make_user(roles=("user", "au-viewer"))
    async with db.get_session() as s:
        await s.execute(
            text("INSERT INTO roles (id,name,description,scope,builtin,permissions) VALUES (:i,'au-viewer','', 'site', false, CAST(:p AS JSON))"),
            {"i": str(uuid.uuid4()), "p": json.dumps(["audit.view"])},
        )
    for path in ("/api/admin/audit", "/api/admin/audit/export", "/api/admin/audit/mcp"):
        api.act_as(plain)
        assert (await api.get(path)).status_code == 403, path
        api.act_as(viewer)
        assert (await api.get(path)).status_code == 200, path
        api.act_as(admin)
        assert (await api.get(path)).status_code == 200, path
    # the viewer sees events but cannot change anything else
    api.act_as(viewer)
    assert (await api.get("/api/admin/users")).status_code == 403


async def test_team_audit_shows_only_that_team_and_needs_team_settings_manage(api, make_user, db):
    owner, member, outsider, site_admin = await make_user(), await make_user(), await make_user(), await make_user(roles=("user", "admin"))
    one = await _team(api, owner, "One")
    two = await _team(api, await make_user(), "Two")
    await _join(db, one["id"], member)
    await _insert(db, action="admin.only", target_type="user")
    api.act_as(owner)
    r = await api.get(f"/api/teams/{one['id']}/audit")
    assert r.status_code == 200
    events = r.json()["events"]
    assert events and {e["team_id"] for e in events} == {one["id"]}
    assert "admin.only" not in {e["action"] for e in events}
    # a client cannot widen the view with a query parameter
    other = await api.get(f"/api/teams/{one['id']}/audit", params={"team_id": two["id"]})
    assert {e["team_id"] for e in other.json()["events"]} == {one["id"]}
    api.act_as(member)  # the default member role lacks team.settings.manage
    assert (await api.get(f"/api/teams/{one['id']}/audit")).status_code == 403
    api.act_as(outsider)
    assert (await api.get(f"/api/teams/{one['id']}/audit")).status_code == 404
    api.act_as(site_admin)  # teams.manage holds every team permission
    assert (await api.get(f"/api/teams/{two['id']}/audit")).status_code == 200


# -- filters and paging ----------------------------------------------------------------------------


async def test_filters(api, make_user, db):
    admin = await make_user(roles=("user", "admin"))
    team = await _team(api, admin)
    now = datetime.now(timezone.utc)
    await _insert(db, action="user.create", actor_id="u1", actor_name="Alice", target_type="user", at=now - timedelta(days=10))
    await _insert(db, action="user.roles.set", actor_id="u2", actor_name="Bob", target_type="user", at=now - timedelta(days=5))
    await _insert(db, action="team.member.add", actor_id="u1", actor_name="Alice", target_type="user", team_id=team["id"], at=now - timedelta(days=1))
    await _insert(db, action="weird_%_action", actor_id="u3", target_type="x")
    api.act_as(admin)

    async def get(**params):
        r = await api.get("/api/admin/audit", params=params)
        assert r.status_code == 200, r.text
        return [e["action"] for e in r.json()["events"]]

    assert set(await get(actor="u1")) == {"user.create", "team.member.add"}
    assert await get(actor="ali") == ["team.member.add", "user.create"]  # name, any case, newest first
    assert set(await get(action="user.")) == {"user.create", "user.roles.set"}
    assert await get(action="user.roles") == ["user.roles.set"]
    assert await get(action="weird_%") == ["weird_%_action"]  # LIKE wildcards are literal
    assert await get(action="%") == []
    assert set(await get(target_type="user")) == {"user.create", "user.roles.set", "team.member.add"}
    assert "team.member.add" in await get(team_id=team["id"])
    assert len(await get(team_id=team["id"])) == 2  # team.create + member add
    assert set(await get(**{"from": (now - timedelta(days=6)).isoformat()})) >= {"user.roles.set", "team.member.add"}
    assert "user.create" not in await get(**{"from": (now - timedelta(days=6)).isoformat()})
    assert await get(**{"to": (now - timedelta(days=7)).isoformat()}) == ["user.create"]
    assert (await api.get("/api/admin/audit", params={"from": "not-a-date"})).status_code == 400
    assert (await api.get("/api/admin/audit", params={"before": "garbage"})).status_code == 400


async def test_keyset_paging_is_stable_and_complete(api, make_user, db):
    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)
    base = datetime.now(timezone.utc) - timedelta(hours=1)
    ids = set()
    for i in range(25):  # groups of 5 share one timestamp: the id breaks the tie
        ids.add(await _insert(db, action="page.test", at=base + timedelta(minutes=i // 5)))
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 10, "action": "page."}
        if cursor:
            params["before"] = cursor
        body = (await api.get("/api/admin/audit", params=params)).json()
        seen += [e["id"] for e in body["events"]]
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and len(seen) == 25 and set(seen) == ids
    ats = [e["at"] for e in (await api.get("/api/admin/audit", params={"limit": 25, "action": "page."})).json()["events"]]
    assert ats == sorted(ats, reverse=True)
    assert (await api.get("/api/admin/audit", params={"limit": 500})).status_code == 422


# -- CSV export ------------------------------------------------------------------------------------


async def test_csv_export_follows_the_filters_and_neutralises_formulas(api, make_user, db):
    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)
    await _insert(db, action="export.keep", target_name="=HYPERLINK(\"http://evil\")", details={"password": "hunter2", "ok": 1})
    await _insert(db, action="export.other")
    r = await api.get("/api/admin/audit/export", params={"action": "export.keep"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][:4] == ["at", "actor_id", "actor_name", "action"]
    assert [row[3] for row in rows[1:]] == ["export.keep"]
    assert rows[1][rows[0].index("target_name")].startswith("'=")
    assert "hunter2" not in r.text  # scrubbed when stored
    (exported,) = await _events(db, action="audit.export")
    assert exported["actor_id"] == admin and exported["details"]["filters"] == {"action": "export.keep"}


# -- MCP app calls ---------------------------------------------------------------------------------


async def test_mcp_audit_endpoint_filters_and_pages(api, make_user, db):
    from database.oauth_models import McpAudit

    admin, caller = await make_user(roles=("user", "admin")), await make_user("au_caller")
    base = datetime.now(timezone.utc) - timedelta(hours=2)
    async with db.get_session() as s:
        for i in range(12):
            s.add(McpAudit(ts=base + timedelta(minutes=i), user_id=caller, client_id="client-a", tool="au_search" if i % 2 else "au_note",
                           scope="memory", args_redacted={"query": "[12 chars]"}, ok=i % 3 != 0, error=None if i % 3 else "boom", duration_ms=5))
    api.act_as(admin)
    body = (await api.get("/api/admin/audit/mcp", params={"limit": 5, "tool": "au_"})).json()
    assert len(body["calls"]) == 5 and body["next_cursor"]
    assert body["calls"][0]["user_name"] == "au_caller" and body["calls"][0]["args"] == {"query": "[12 chars]"}
    seen = [c["id"] for c in body["calls"]]
    while body["next_cursor"]:
        body = (await api.get("/api/admin/audit/mcp", params={"limit": 5, "tool": "au_", "before": body["next_cursor"]})).json()
        seen += [c["id"] for c in body["calls"]]
    assert len(seen) == 12 == len(set(seen))
    only_search = (await api.get("/api/admin/audit/mcp", params={"tool": "au_search", "limit": 50})).json()["calls"]
    assert len(only_search) == 6 and {c["tool"] for c in only_search} == {"au_search"}
    failed = (await api.get("/api/admin/audit/mcp", params={"ok": "false", "tool": "au_", "limit": 50})).json()["calls"]
    assert len(failed) == 4 and all(not c["ok"] and c["error"] == "boom" for c in failed)
    assert len((await api.get("/api/admin/audit/mcp", params={"user": "au_call", "tool": "au_", "limit": 50})).json()["calls"]) == 12
    assert (await api.get("/api/admin/audit/mcp", params={"user": "nobody-here", "limit": 50})).json()["calls"] == []


# -- retention -------------------------------------------------------------------------------------


async def test_retention_setting_defaults_validates_and_drives_the_purge(api, make_user, db):
    from services.audit import purge_audit_events

    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)
    assert (await api.get("/api/admin/settings")).json()["audit_retention_days"] == 365
    assert (await api.put("/api/admin/settings", json={"audit_retention_days": 10})).status_code == 400
    assert (await api.put("/api/admin/settings", json={"audit_retention_days": 99999})).status_code == 400
    now = datetime.now(timezone.utc)
    await _insert(db, action="old.400", at=now - timedelta(days=400))
    await _insert(db, action="old.100", at=now - timedelta(days=100))
    await _insert(db, action="new.1", at=now - timedelta(days=1))
    assert await purge_audit_events(force=True) == 1  # the 365-day default
    assert (await api.put("/api/admin/settings", json={"audit_retention_days": 30})).json()["audit_retention_days"] == 30
    assert await purge_audit_events(force=True) == 1
    remaining = await _actions(db)
    assert "old.100" not in remaining and "new.1" in remaining and "settings.update" in remaining
    # an hourly throttle unless forced
    await _insert(db, action="old.again", at=now - timedelta(days=500))
    assert await purge_audit_events() == 0
    assert await purge_audit_events(force=True) == 1


async def test_settings_event_names_the_keys_not_the_values(api, make_user, db):
    admin = await make_user(roles=("user", "admin"))
    api.act_as(admin)
    await api.put("/api/admin/settings", json={"registration_mode": "invite", "audit_retention_days": 120})
    (event,) = await _events(db, action="settings.update")
    assert event["details"] == {"keys": ["registration_mode", "audit_retention_days"]}
