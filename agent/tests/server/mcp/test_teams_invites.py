"""Teams, member escalation rules, invites and sign-up modes (real Postgres).

Lives next to the MCP tests to reuse their migrated-database fixtures (``db``, ``make_user``).
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def api(db):
    from database.auth_models import User
    from middleware.auth_middleware import get_current_user
    from servers.chat.chat_server import app
    from servers.chat.mcp import store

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


@pytest_asyncio.fixture(autouse=True)
async def clean(db):
    yield
    async with db.get_session() as s:
        await s.execute(text("DELETE FROM invites"))
        await s.execute(text("DELETE FROM teams"))
        await s.execute(text("DELETE FROM server_settings WHERE key IN ('registration_mode','team_creation')"))
        await s.execute(text("DELETE FROM users WHERE email LIKE '%@reg.example.com'"))
        await s.execute(text("DELETE FROM roles WHERE builtin = false AND name LIKE 'tt-%'"))


async def _role_id(db, name, scope="team"):
    async with db.get_session() as s:
        return (
            await s.execute(text("SELECT id FROM roles WHERE scope=:s AND name=:n"), {"s": scope, "n": name})
        ).scalar_one()


async def _custom_team_role(db, perms):
    rid = str(uuid.uuid4())
    async with db.get_session() as s:
        await s.execute(
            text("INSERT INTO roles (id,name,description,scope,builtin,permissions) VALUES (:i,:n,'', 'team', false, CAST(:p AS JSON))"),
            {"i": rid, "n": f"tt-{rid[:6]}", "p": __import__("json").dumps(perms)},
        )
    return rid


async def _team(api, owner, name="Alpha"):
    api.act_as(owner)
    r = await api.post("/api/teams", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


async def _join(api, db, team_id, user_id, role="member"):
    from services import teams as ts

    async with db.get_session() as s:
        assert await ts.add_member(s, team_id, user_id, await _role_id(db, role))


# -- migration ---------------------------------------------------------------------------------


async def test_migration_creates_the_tables(db):
    async with db.get_session() as s:
        cols = {
            r[0]
            for r in await s.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_name='invites'")
            )
        }
        assert {"token_hash", "team_id", "team_role_id", "site_role", "max_uses", "uses", "revoked_at", "note"} <= cols
        assert (await s.execute(text("SELECT count(*) FROM team_members"))).scalar() == 0
        assert (await s.execute(text("SELECT count(*) FROM teams"))).scalar() == 0


# -- team CRUD and permissions -----------------------------------------------------------------


async def test_create_team_makes_creator_owner_and_lists_it(api, make_user):
    u = await make_user()
    team = await _team(api, u)
    assert team["my_role"]["name"] == "owner" and team["member_count"] == 1
    assert "team.delete" in team["my_permissions"]
    mine = (await api.get("/api/teams")).json()["teams"]
    assert [t["id"] for t in mine] == [team["id"]]
    api.act_as(await make_user())
    assert (await api.get("/api/teams")).json()["teams"] == []
    assert (await api.get(f"/api/teams/{team['id']}")).status_code == 404


async def test_team_creation_setting(api, make_user):
    admin, user = await make_user(roles=("admin",)), await make_user()
    api.act_as(admin)
    assert (await api.put("/api/admin/settings", json={"team_creation": "admins"})).json()["team_creation"] == "admins"
    api.act_as(user)
    assert (await api.post("/api/teams", json={"name": "No"})).status_code == 403
    api.act_as(admin)
    assert (await api.post("/api/teams", json={"name": "Yes"})).status_code == 201
    assert (await api.put("/api/admin/settings", json={"team_creation": "bogus"})).status_code == 400


async def test_settings_need_settings_manage(api, make_user):
    api.act_as(await make_user())
    assert (await api.get("/api/admin/settings")).status_code == 403
    assert (await api.get("/api/admin/teams")).status_code == 403
    assert (await api.get("/api/admin/invites")).status_code == 403


async def test_patch_and_delete_need_team_permissions(api, make_user, db):
    owner, member = await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(api, db, team["id"], member)
    api.act_as(member)
    assert (await api.patch(f"/api/teams/{team['id']}", json={"name": "X"})).status_code == 403
    assert (await api.delete(f"/api/teams/{team['id']}")).status_code == 403
    api.act_as(owner)
    assert (await api.patch(f"/api/teams/{team['id']}", json={"name": "Beta"})).json()["name"] == "Beta"
    assert (await api.delete(f"/api/teams/{team['id']}")).status_code == 200
    assert (await api.get(f"/api/teams/{team['id']}")).status_code == 404


async def test_teams_manage_holder_has_every_team_permission(api, make_user):
    owner, admin = await make_user(), await make_user(roles=("admin",))
    team = await _team(api, owner)
    api.act_as(admin)
    assert (await api.get(f"/api/teams/{team['id']}")).status_code == 200
    teams = (await api.get("/api/admin/teams")).json()["teams"]
    assert team["id"] in [t["id"] for t in teams]
    assert (await api.delete(f"/api/teams/{team['id']}")).status_code == 200


async def test_team_roles_list_is_team_scope_only(api, make_user):
    api.act_as(await make_user())
    roles = (await api.get("/api/teams/roles")).json()["roles"]
    assert {r["name"] for r in roles} >= {"owner", "admin", "member"}
    assert all("id" in r for r in roles)


# -- member escalation rules and the last-owner guard ------------------------------------------


async def test_add_member_by_username_or_email(api, make_user, db):
    owner, other = await make_user(), await make_user("zed")
    team = await _team(api, owner)
    member_role = await _role_id(db, "member")
    r = await api.post(f"/api/teams/{team['id']}/members", json={"user": "ZED", "role_id": member_role})
    assert r.status_code == 201
    assert (await api.post(f"/api/teams/{team['id']}/members", json={"user": "zed@example.test", "role_id": member_role})).status_code == 409
    assert (await api.post(f"/api/teams/{team['id']}/members", json={"user": "nobody", "role_id": member_role})).status_code == 404
    site_role = await _role_id(db, "user", "site")
    assert (await api.post(f"/api/teams/{team['id']}/members", json={"user": "zed", "role_id": site_role})).status_code in (400, 409)
    members = (await api.get(f"/api/teams/{team['id']}/members")).json()["members"]
    assert {m["username"] for m in members} >= {"zed"} and "email" in members[0]
    api.act_as(other)
    assert "email" not in (await api.get(f"/api/teams/{team['id']}/members")).json()["members"][0]


async def test_cannot_give_a_role_with_permissions_you_lack(api, make_user, db):
    owner, manager, target = await make_user(), await make_user(), await make_user("tgt")
    narrow = await _custom_team_role(db, ["team.members.manage"])
    team = await _team(api, owner)
    await _join(api, db, team["id"], manager)
    async with db.get_session() as s:
        await s.execute(text("UPDATE team_members SET role_id=:r WHERE user_id=:u"), {"r": narrow, "u": manager})
    api.act_as(manager)
    admin_role = await _role_id(db, "admin")
    r = await api.post(f"/api/teams/{team['id']}/members", json={"user": "tgt", "role_id": admin_role})
    assert r.status_code == 403
    ok = await api.post(f"/api/teams/{team['id']}/members", json={"user": "tgt", "role_id": narrow})
    assert ok.status_code == 201
    # a member with a role they cannot reach cannot be changed or removed by the narrow manager
    api.act_as(owner)
    await api.patch(f"/api/teams/{team['id']}/members/{target}", json={"role_id": admin_role})
    api.act_as(manager)
    assert (await api.patch(f"/api/teams/{team['id']}/members/{target}", json={"role_id": narrow})).status_code == 403
    assert (await api.delete(f"/api/teams/{team['id']}/members/{target}")).status_code == 403


async def test_only_an_owner_can_grant_or_touch_owner(api, make_user, db):
    owner, admin = await make_user(), await make_user("adm")
    team = await _team(api, owner)
    await _join(api, db, team["id"], admin, "admin")
    owner_role, member_role = await _role_id(db, "owner"), await _role_id(db, "member")
    api.act_as(admin)
    assert (await api.patch(f"/api/teams/{team['id']}/members/{admin}", json={"role_id": owner_role})).status_code == 403
    assert (await api.patch(f"/api/teams/{team['id']}/members/{owner}", json={"role_id": member_role})).status_code == 403
    assert (await api.delete(f"/api/teams/{team['id']}/members/{owner}")).status_code == 403
    api.act_as(owner)
    assert (await api.patch(f"/api/teams/{team['id']}/members/{admin}", json={"role_id": owner_role})).status_code == 200


async def test_last_owner_guard(api, make_user, db):
    owner, other = await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(api, db, team["id"], other)
    member_role, owner_role = await _role_id(db, "member"), await _role_id(db, "owner")
    base = f"/api/teams/{team['id']}/members"
    assert (await api.patch(f"{base}/{owner}", json={"role_id": member_role})).status_code == 409
    assert (await api.delete(f"{base}/{owner}")).status_code == 409  # leaving
    assert (await api.patch(f"{base}/{other}", json={"role_id": owner_role})).status_code == 200
    assert (await api.patch(f"{base}/{owner}", json={"role_id": member_role})).status_code == 200
    api.act_as(other)
    assert (await api.delete(f"{base}/{other}")).status_code == 409
    api.act_as(owner)  # now a plain member can leave
    assert (await api.delete(f"{base}/{owner}")).status_code == 200


async def test_member_can_leave_but_not_remove_others(api, make_user, db):
    owner, a, b = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(api, db, team["id"], a)
    await _join(api, db, team["id"], b)
    api.act_as(a)
    assert (await api.delete(f"/api/teams/{team['id']}/members/{b}")).status_code == 403
    assert (await api.delete(f"/api/teams/{team['id']}/members/{a}")).status_code == 200


async def test_team_role_in_use_cannot_be_deleted(api, make_user, db):
    admin, owner = await make_user(roles=("admin",)), await make_user()
    role = await _custom_team_role(db, ["team.documents.write"])
    team = await _team(api, owner)
    async with db.get_session() as s:
        await s.execute(text("UPDATE team_members SET role_id=:r WHERE user_id=:u"), {"r": await _role_id(db, "owner"), "u": owner})
    await _join(api, db, team["id"], await make_user())
    async with db.get_session() as s:
        await s.execute(text("UPDATE team_members SET role_id=:r WHERE team_id=:t AND user_id<>:u"), {"r": role, "t": team["id"], "u": owner})
    api.act_as(admin)
    assert (await api.delete(f"/api/admin/roles/{role}")).status_code == 409


# -- invites -----------------------------------------------------------------------------------


async def _site_invite(api, actor, **body):
    api.act_as(actor)
    r = await api.post("/api/admin/invites", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def test_invite_token_is_returned_once_and_stored_hashed(api, make_user, db):
    import hashlib

    admin = await make_user(roles=("admin",))
    inv = await _site_invite(api, admin, note="hi")
    assert inv["link"] == f"/invite/{inv['token']}" and len(inv["token"]) >= 32
    async with db.get_session() as s:
        stored = (await s.execute(text("SELECT token_hash FROM invites WHERE id=:i"), {"i": inv["id"]})).scalar_one()
        assert stored == hashlib.sha256(inv["token"].encode()).hexdigest() != inv["token"]
    listed = (await api.get("/api/admin/invites")).json()["invites"]
    assert "token" not in listed[0] and "token_hash" not in listed[0] and listed[0]["status"] == "active"


async def test_invite_defaults_and_limits(api, make_user):
    from datetime import datetime

    admin = await make_user(roles=("admin",))
    inv = await _site_invite(api, admin)
    days = (datetime.fromisoformat(inv["expires_at"]) - datetime.utcnow()).days
    assert days in (6, 7) and inv["site_role"] == "user"
    api.act_as(admin)
    assert (await api.post("/api/admin/invites", json={"expires_in_days": 31})).status_code == 400
    assert (await api.post("/api/admin/invites", json={"max_uses": 0})).status_code == 400
    assert (await api.post("/api/admin/invites", json={"site_role": "nope"})).status_code == 400


async def test_site_invite_cannot_grant_a_role_above_the_creator(api, make_user, db):
    async with db.get_session() as s:
        await s.execute(
            text("INSERT INTO roles (id,name,description,scope,builtin,permissions) VALUES (:i,'tt-inv','', 'site', false, CAST(:p AS JSON))"),
            {"i": str(uuid.uuid4()), "p": '["invites.manage"]'},
        )
    inviter = await make_user(roles=("tt-inv",))
    api.act_as(inviter)
    assert (await api.post("/api/admin/invites", json={"site_role": "admin"})).status_code == 403
    assert (await api.post("/api/admin/invites", json={})).status_code == 201
    async with db.get_session() as s:
        await s.execute(text("DELETE FROM user_roles WHERE role='tt-inv'"))
        await s.execute(text("DELETE FROM roles WHERE name='tt-inv'"))


async def test_team_invite_rules(api, make_user, db):
    owner, member = await make_user(), await make_user()
    team = await _team(api, owner)
    await _join(api, db, team["id"], member)
    base = f"/api/teams/{team['id']}/invites"
    api.act_as(member)
    assert (await api.post(base, json={})).status_code == 403
    assert (await api.get(base)).status_code == 403
    api.act_as(owner)
    admin_role = await _role_id(db, "admin")
    r = await api.post(base, json={"team_role_id": admin_role, "site_role": "admin"})
    assert r.status_code == 201
    assert r.json()["site_role"] == "user" and r.json()["team_role_name"] == "admin"
    assert (await api.get(base)).json()["invites"][0]["team_name"] == "Alpha"
    # an admin-role manager cannot mint owner invites
    adm = await make_user()
    await _join(api, db, team["id"], adm, "admin")
    api.act_as(adm)
    assert (await api.post(base, json={"team_role_id": await _role_id(db, "owner")})).status_code == 403
    api.act_as(owner)
    assert (await api.delete(f"{base}/{r.json()['id']}")).status_code == 200
    assert (await api.get(base)).json()["invites"][0]["status"] == "revoked"


async def test_preview_is_public_and_minimal(api, make_user):
    owner = await make_user("boss")
    team = await _team(api, owner, "Gamma")
    api.act_as(owner)
    inv = (await api.post(f"/api/teams/{team['id']}/invites", json={})).json()
    from servers.chat.chat_server import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        r = await anon.get(f"/api/invites/{inv['token']}")
        assert r.status_code == 200
        assert r.json() == {"status": "active", "team_name": "Gamma", "invited_by": "boss"}
        assert (await anon.get("/api/invites/nope")).status_code == 404


async def test_accept_joins_team_with_role_once(api, make_user, db):
    owner, joiner = await make_user(), await make_user()
    team = await _team(api, owner)
    inv = (await api.post(f"/api/teams/{team['id']}/invites", json={"max_uses": 5})).json()
    api.act_as(joiner)
    r = await api.post(f"/api/invites/{inv['token']}/accept")
    assert r.json()["joined"] is True
    again = (await api.post(f"/api/invites/{inv['token']}/accept")).json()
    assert again["joined"] is False and again["already_member"] is True
    api.act_as(owner)
    row = (await api.get(f"/api/teams/{team['id']}/invites")).json()["invites"][0]
    assert row["uses"] == 1
    members = {m["username"]: m["role_name"] for m in (await api.get(f"/api/teams/{team['id']}/members")).json()["members"]}
    assert members[(await _username(db, joiner))] == "member"


async def _username(db, uid):
    async with db.get_session() as s:
        return (await s.execute(text("SELECT username FROM users WHERE id=:i"), {"i": uid})).scalar_one()


async def test_accept_rejects_revoked_expired_and_used_up(api, make_user, db):
    owner, u1, u2 = await make_user(), await make_user(), await make_user()
    team = await _team(api, owner)
    base = f"/api/teams/{team['id']}/invites"
    revoked = (await api.post(base, json={})).json()
    await api.delete(f"{base}/{revoked['id']}")
    expired = (await api.post(base, json={})).json()
    async with db.get_session() as s:
        await s.execute(text("UPDATE invites SET expires_at = now() - interval '1 hour' WHERE id=:i"), {"i": expired["id"]})
    single = (await api.post(base, json={"max_uses": 1})).json()
    api.act_as(u1)
    assert (await api.post(f"/api/invites/{revoked['token']}/accept")).status_code == 400
    assert (await api.post(f"/api/invites/{expired['token']}/accept")).status_code == 400
    assert (await api.post(f"/api/invites/{single['token']}/accept")).json()["joined"] is True
    api.act_as(u2)
    assert (await api.post(f"/api/invites/{single['token']}/accept")).status_code == 400
    api.act_as(owner)
    statuses = {i["id"]: i["status"] for i in (await api.get(base)).json()["invites"]}
    assert statuses == {revoked["id"]: "revoked", expired["id"]: "expired", single["id"]: "used_up"}


async def test_max_uses_holds_under_concurrency(db, make_user, api):
    from database.database import get_database_manager
    from services import teams as ts

    owner = await make_user()
    team = await _team(api, owner)
    inv = (await api.post(f"/api/teams/{team['id']}/invites", json={"max_uses": 3})).json()

    async def claim():
        async with db.get_session() as s:
            try:
                await ts.claim_invite(s, inv["token"])
                return True
            except Exception:
                return False

    results = await asyncio.gather(*[claim() for _ in range(12)])
    assert sum(results) == 3
    async with db.get_session() as s:
        assert (await s.execute(text("SELECT uses FROM invites WHERE id=:i"), {"i": inv["id"]})).scalar_one() == 3


# -- sign-up mode ------------------------------------------------------------------------------


async def _register(anon, n, token=None):
    body = {"username": f"reg{n}{uuid.uuid4().hex[:6]}", "password": "pw-secret-123"}
    body["email"] = f"{body['username']}@reg.example.com"
    if token:
        body["invite_token"] = token
    return await anon.post("/api/auth/register", json=body)


async def test_registration_modes(api, make_user, db):
    from servers.chat.chat_server import app

    admin = await make_user(roles=("admin",))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/auth/registration")).json()["mode"] == "open"
        assert (await _register(anon, 1)).status_code == 201
        api.act_as(admin)
        await api.put("/api/admin/settings", json={"registration_mode": "invite"})
        assert (await anon.get("/api/auth/registration")).json()["mode"] == "invite"
        denied = await _register(anon, 2)
        assert denied.status_code == 403 and "invitation" in denied.json()["detail"]
        assert (await _register(anon, 3, "bogus-token")).status_code == 404
        inv = await _site_invite(api, admin, max_uses=1)
        ok = await _register(anon, 4, inv["token"])
        assert ok.status_code == 201 and ok.json()["roles"] == ["user"]
        assert (await _register(anon, 5, inv["token"])).status_code == 400  # used up


async def test_invite_registration_joins_team_and_keeps_use_on_success_only(api, make_user, db):
    from servers.chat.chat_server import app

    owner = await make_user()
    team = await _team(api, owner)
    inv = (await api.post(f"/api/teams/{team['id']}/invites", json={"max_uses": 2})).json()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        r = await _register(anon, 6, inv["token"])
        assert r.status_code == 201
        clash = await anon.post(
            "/api/auth/register",
            json={"username": r.json()["username"], "email": "x@reg.example.com", "password": "pw-secret-123", "invite_token": inv["token"]},
        )
        assert clash.status_code == 400  # duplicate username releases the claimed use
    api.act_as(owner)
    assert (await api.get(f"/api/teams/{team['id']}/invites")).json()["invites"][0]["uses"] == 1
    names = {m["username"] for m in (await api.get(f"/api/teams/{team['id']}/members")).json()["members"]}
    assert r.json()["username"] in names


async def test_first_user_is_exempt_from_invite_only(db, monkeypatch):
    """No users yet: invite mode still lets the first account in, and it becomes admin."""
    from servers.chat.chat_server import app

    created = []

    async def fake_list_users(self, limit=1, **kw):
        return []

    from services.user_management_service import UserManagementService

    monkeypatch.setattr(UserManagementService, "list_users", fake_list_users)
    async with db.get_session() as s:
        await s.execute(text("INSERT INTO server_settings (key,value) VALUES ('registration_mode','\"invite\"') ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        info = (await anon.get("/api/auth/registration")).json()
        assert info == {"mode": "invite", "first_user": True}
        r = await _register(anon, 7)
        assert r.status_code == 201 and r.json()["roles"] == ["admin"]


# -- live permissions --------------------------------------------------------------------------


async def test_membership_changes_refresh_cached_permissions(api, make_user, db, monkeypatch):
    from services import live_permissions as lp

    calls = []

    async def spy(user_ids=None, *, revoke=False):
        calls.append(None if user_ids is None else set(user_ids))

    import servers.chat.routes.teams as routes_teams
    import servers.chat.routes.roles as routes_roles

    monkeypatch.setattr(routes_teams, "refresh_cached_permissions", spy)
    monkeypatch.setattr(lp, "refresh_cached_permissions", spy)
    owner, other = await make_user(), await make_user("peer")
    team = await _team(api, owner)
    assert {owner} in calls
    calls.clear()
    await api.post(f"/api/teams/{team['id']}/members", json={"user": "peer", "role_id": await _role_id(db, "member")})
    assert any(c and other in c for c in calls)
    calls.clear()
    admin = await make_user(roles=("admin",))
    api.act_as(admin)
    rid = await _custom_team_role(db, [])
    await api.patch(f"/api/admin/roles/{rid}", json={"description": "x"})
    assert None in calls  # a role definition change refreshes every connected user


async def test_refresh_cached_permissions_updates_the_connection_manager(db, make_user, api):
    from servers.chat import chat_server
    from services.live_permissions import refresh_cached_permissions

    owner = await make_user()
    team = await _team(api, owner)
    cm = chat_server.ConnectionManager(session_timeout_minutes=1)
    cm.active_connections[owner] = [object()]
    cm.user_roles[owner] = set()
    prev = chat_server._connection_manager
    chat_server._connection_manager = cm
    try:
        await refresh_cached_permissions([owner])
        assert cm.user_roles[owner] == {"user"}
        assert "team.delete" in cm.user_team_permissions[owner][team["id"]]
        await refresh_cached_permissions([owner], revoke=True)
        assert cm.user_permissions[owner] == set() and cm.user_team_permissions[owner] == {}
    finally:
        chat_server._connection_manager = prev


def test_new_resources_are_registered():
    from events.resource_events import RESOURCES

    assert {"team", "team_member", "invite"} <= RESOURCES


# -- removing a user who owns teams --------------------------------------------------------------


async def test_delete_user_refused_when_last_owner_of_a_team_with_others(api, make_user, db):
    admin, owner, other = await make_user(roles=("admin",)), await make_user(), await make_user()
    team = await _team(api, owner, "Crew")
    await _join(api, db, team["id"], other)
    api.act_as(admin)
    r = await api.delete(f"/api/admin/users/{owner}")
    assert r.status_code == 409 and "Crew" in r.json()["detail"] and "Transfer ownership" in r.json()["detail"]
    r = await api.put(f"/api/admin/users/{owner}", json={"is_active": False})
    assert r.status_code == 409 and "Crew" in r.json()["detail"]
    # with a second owner both succeed
    api.act_as(owner)
    await api.patch(f"/api/teams/{team['id']}/members/{other}", json={"role_id": await _role_id(db, "owner")})
    api.act_as(admin)
    assert (await api.put(f"/api/admin/users/{owner}", json={"is_active": False})).status_code == 200
    assert (await api.delete(f"/api/admin/users/{owner}")).status_code == 200


async def test_deactivating_a_sole_member_owner_is_allowed_and_keeps_ownership(api, make_user, db):
    admin, owner = await make_user(roles=("admin",)), await make_user()
    team = await _team(api, owner, "Solo")
    api.act_as(admin)
    assert (await api.put(f"/api/admin/users/{owner}", json={"is_active": False})).status_code == 200
    async with db.get_session() as s:
        n = (await s.execute(text("SELECT count(*) FROM team_members WHERE team_id=:t AND user_id=:u"), {"t": team["id"], "u": owner})).scalar()
    assert n == 1


async def test_deleting_the_only_member_deletes_the_team(api, make_user, db):
    admin, owner = await make_user(roles=("admin",)), await make_user()
    team = await _team(api, owner, "Lonely")
    api.act_as(admin)
    assert (await api.delete(f"/api/admin/users/{owner}")).status_code == 200
    async with db.get_session() as s:
        assert (await s.execute(text("SELECT count(*) FROM teams WHERE id=:t"), {"t": team["id"]})).scalar() == 0
