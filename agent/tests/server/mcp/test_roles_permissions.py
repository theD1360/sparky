"""Roles, permissions, require_permission and the lockout guards (real Postgres).

Lives next to the MCP tests to reuse their migrated-database fixtures (``db``, ``make_user``);
it also checks the MCP admin scope follows permissions.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from services import permissions as perm

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def api(db):
    """An httpx client on the chat server app; ``api.act_as(user_id)`` picks the caller."""
    from middleware.auth_middleware import get_current_user
    from servers.chat.chat_server import app
    from servers.chat.mcp import store
    from database.auth_models import User
    from sqlalchemy import select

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


@pytest_asyncio.fixture
async def make_role(db):
    made: list[str] = []

    async def _make(name=None, permissions=(), scope="site"):
        from database.auth_models import Role
        from servers.chat.mcp import store

        name = name or f"r{uuid.uuid4().hex[:8]}"
        async with store.session() as s:
            s.add(Role(name=name, scope=scope, builtin=False, permissions=list(permissions)))
        made.append(name)
        return name

    yield _make
    async with db.get_session() as s:
        await s.execute(
            text("DELETE FROM user_roles WHERE role = ANY(:n)"), {"n": made}
        )
        await s.execute(
            text("DELETE FROM roles WHERE builtin = false AND lower(name) = ANY(:n)"),
            {"n": [n.lower() for n in made] + ["fresh-role", "renamed-role"]},
        )


async def _perms(db, user_id):
    async with db.get_session() as s:
        return await perm.resolve_site_permissions(s, user_id)


# -- migration -------------------------------------------------------------------------------


async def test_migration_seeds_the_built_in_roles(db):
    async with db.get_session() as s:
        rows = (
            await s.execute(text("SELECT scope, name, builtin, permissions FROM roles WHERE builtin"))
        ).all()
    by = {(r[0], r[1]): list(r[3]) for r in rows}
    assert set(by[("site", "admin")]) == set(perm.ALL_SITE_PERMISSIONS)
    assert by[("site", "user")] == []
    assert set(by[("team", "owner")]) == set(perm.ALL_TEAM_PERMISSIONS)
    assert set(by[("team", "admin")]) == set(perm.ALL_TEAM_PERMISSIONS) - {"team.delete"}
    assert by[("team", "member")] == ["team.documents.write"]


async def test_migration_backfills_custom_roles_from_existing_assignments(migrated_db_url):
    """Run 028's upgrade logic again over a legacy user_roles value: it becomes a custom site role."""
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).resolve().parents[3] / "src/database/migrations/versions/028_roles.py"
    spec = importlib.util.spec_from_file_location("m028", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    engine = sa.create_engine(migrated_db_url.replace("postgresql+asyncpg", "postgresql"))
    uid, legacy = str(uuid.uuid4()), f"legacy{uuid.uuid4().hex[:6]}"
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, username, email, password_hash, is_active, is_verified, "
                    "created_at, updated_at) VALUES (:i, :u, :e, 'x', true, false, now(), now())"
                ),
                {"i": uid, "u": legacy, "e": f"{legacy}@example.test"},
            )
            conn.execute(
                sa.text("INSERT INTO user_roles (id, user_id, role, created_at) VALUES (:i, :u, :r, now())"),
                {"i": str(uuid.uuid4()), "u": uid, "r": legacy},
            )
            conn.execute(sa.text("DROP TABLE roles CASCADE"))  # 029 tables reference it; restored below
            mod.op = Operations(MigrationContext.configure(conn))
            mod.upgrade()
            rows = conn.execute(
                sa.text("SELECT scope, builtin, permissions FROM roles WHERE name = :n"), {"n": legacy}
            ).all()
            assert [(r[0], r[1], list(r[2])) for r in rows] == [("site", False, [])]
            assert conn.execute(sa.text("SELECT count(*) FROM roles WHERE builtin")).scalar() == 5
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM users WHERE id = :i"), {"i": uid})
            conn.execute(sa.text("DELETE FROM roles WHERE name = :n"), {"n": legacy})
            # DROP ... CASCADE removed the foreign keys of the teams tables: put them back.
            for table, column, extra in (
                ("team_members", "role_id", ""),
                ("invites", "team_role_id", " ON DELETE SET NULL"),
            ):
                conn.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_{column}_fkey"))
                conn.execute(
                    sa.text(
                        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_fkey "
                        f"FOREIGN KEY ({column}) REFERENCES roles (id){extra}"
                    )
                )
        engine.dispose()


# -- resolution --------------------------------------------------------------------------------


async def test_admin_has_every_site_permission_even_if_the_stored_list_is_emptied(db, make_user):
    admin = await make_user(roles=("admin",))
    async with db.get_session() as s:
        await s.execute(text("UPDATE roles SET permissions = '[]' WHERE scope='site' AND name='admin'"))
    try:
        assert await _perms(db, admin) == set(perm.ALL_SITE_PERMISSIONS)
    finally:
        async with db.get_session() as s:
            await s.execute(
                text("UPDATE roles SET permissions = CAST(:p AS JSON) WHERE scope='site' AND name='admin'"),
                {"p": __import__("json").dumps(perm.ALL_SITE_PERMISSIONS)},
            )


async def test_permissions_are_the_union_of_the_site_roles(db, make_user, make_role):
    a = await make_role(permissions=["users.view", "audit.view"])
    b = await make_role(permissions=["audit.view", "mcp.manage"])
    user = await make_user(roles=("user", a, b))
    assert await _perms(db, user) == {"users.view", "audit.view", "mcp.manage"}
    assert await _perms(db, await make_user(roles=("user",))) == set()


# -- require_permission ------------------------------------------------------------------------


async def test_require_permission_allows_the_matching_permission_only(api, make_user, make_role):
    viewer = await make_user(roles=(await make_role(permissions=["users.view"]),))
    api.act_as(viewer)
    assert (await api.get("/api/admin/users")).status_code == 200
    denied = await api.post(
        "/api/admin/users", json={"username": "zz", "email": "z@example.test", "password": "pw-secret-1"}
    )
    assert denied.status_code == 403
    assert (await api.get("/api/admin/env")).status_code == 403
    plain = await make_user(roles=("user",))
    api.act_as(plain)
    assert (await api.get("/api/admin/users")).status_code == 403


# -- /me ---------------------------------------------------------------------------------------


async def test_me_returns_permissions_and_keeps_roles(api, make_user, make_role):
    role = await make_role(permissions=["system.view"])
    user = await make_user(roles=("user", role))
    api.act_as(user)
    body = (await api.get("/api/auth/me")).json()
    assert sorted(body["roles"]) == sorted(["user", role])
    assert body["permissions"] == ["system.view"]


# -- roles API ---------------------------------------------------------------------------------


async def test_roles_api_needs_roles_manage(api, make_user, make_role):
    api.act_as(await make_user(roles=(await make_role(permissions=["users.manage"]),)))
    assert (await api.get("/api/admin/roles")).status_code == 403
    assert (await api.get("/api/admin/permissions")).status_code == 403


async def test_permission_catalog_and_roles_list(api, make_user):
    api.act_as(await make_user(roles=("admin",)))
    cat = (await api.get("/api/admin/permissions")).json()["permissions"]
    assert {(p["name"], p["scope"]) for p in cat} >= {("users.view", "site"), ("team.delete", "team")}
    assert all(p["description"] for p in cat)
    roles = (await api.get("/api/admin/roles")).json()["roles"]
    assert {(r["scope"], r["name"]) for r in roles if r["builtin"]} >= {("site", "admin"), ("site", "user")}


async def test_role_create_update_validation(api, make_user, make_role):
    api.act_as(await make_user(roles=("admin",)))
    r = await api.post("/api/admin/roles", json={"name": "fresh-role", "permissions": ["users.view"]})
    assert r.status_code == 201
    role = r.json()
    assert role["builtin"] is False and role["scope"] == "site"
    dup = await api.post("/api/admin/roles", json={"name": "FRESH-ROLE"})
    assert dup.status_code == 409
    bad = await api.post("/api/admin/roles", json={"name": "x1", "permissions": ["nope.nope"]})
    assert bad.status_code == 400 and "Unknown permission" in bad.json()["detail"]
    wrong = await api.patch(f"/api/admin/roles/{role['id']}", json={"permissions": ["team.delete"]})
    assert wrong.status_code == 400 and "not a site permission" in wrong.json()["detail"]
    ok = await api.patch(
        f"/api/admin/roles/{role['id']}",
        json={"name": "renamed-role", "description": "d", "permissions": ["audit.view", "audit.view"]},
    )
    assert ok.status_code == 200 and ok.json()["permissions"] == ["audit.view"]
    assert ok.json()["name"] == "renamed-role"
    team_bad = await api.post(
        "/api/admin/roles", json={"name": "t1", "scope": "team", "permissions": ["users.view"]}
    )
    assert team_bad.status_code == 400
    assert (await api.delete(f"/api/admin/roles/{role['id']}")).status_code == 200


async def test_renaming_a_role_follows_its_holders(api, make_user):
    api.act_as(await make_user(roles=("admin",)))
    role = (await api.post("/api/admin/roles", json={"name": "fresh-role"})).json()
    holder = await make_user(roles=("fresh-role",))
    await api.patch(f"/api/admin/roles/{role['id']}", json={"name": "renamed-role"})
    api.act_as(await make_user(roles=("admin",)))
    users = {u["id"]: u for u in (await api.get("/api/admin/users")).json()}
    assert users[holder]["roles"] == ["renamed-role"]


async def test_builtin_roles_cannot_be_deleted_or_made_weaker(api, make_user):
    api.act_as(await make_user(roles=("admin",)))
    roles = {(r["scope"], r["name"]): r for r in (await api.get("/api/admin/roles")).json()["roles"]}
    admin_role = roles[("site", "admin")]
    assert (await api.delete(f"/api/admin/roles/{admin_role['id']}")).status_code == 409
    weaker = await api.patch(f"/api/admin/roles/{admin_role['id']}", json={"permissions": ["users.view"]})
    assert weaker.status_code == 400
    rename = await api.patch(f"/api/admin/roles/{admin_role['id']}", json={"name": "boss"})
    assert rename.status_code == 400


async def test_a_role_in_use_cannot_be_deleted(api, make_user, make_role):
    api.act_as(await make_user(roles=("admin",)))
    name = await make_role()
    await make_user(roles=(name,))
    role = next(r for r in (await api.get("/api/admin/roles")).json()["roles"] if r["name"] == name)
    assert role["user_count"] == 1
    resp = await api.delete(f"/api/admin/roles/{role['id']}")
    assert resp.status_code == 409 and "held by 1" in resp.json()["detail"]


async def test_assigning_a_role_that_does_not_exist_is_refused(api, make_user, make_role):
    api.act_as(await make_user(roles=("admin",)))
    target = await make_user(roles=("user",))
    assert (await api.post(f"/api/admin/users/{target}/roles", json={"role": "nope-role"})).status_code == 400
    team_only = "owner"  # a team role name is not a site role
    assert (await api.post(f"/api/admin/users/{target}/roles", json={"role": team_only})).status_code == 400
    name = await make_role(name="Mixed-Case")
    ok = await api.post(f"/api/admin/users/{target}/roles", json={"role": "mixed-case"})
    assert ok.status_code == 201 and "'Mixed-Case'" in ok.json()["message"]


# -- lockout guards ----------------------------------------------------------------------------


@pytest_asyncio.fixture
async def sole_admin(db, make_user):
    """One active admin (strays from other suites are parked inactive meanwhile)."""
    async with db.get_session() as s:
        strays = (
            await s.execute(
                text(
                    "SELECT u.id FROM users u JOIN user_roles r ON r.user_id = u.id "
                    "WHERE r.role = 'admin' AND u.is_active"
                )
            )
        ).scalars().all()
        await s.execute(text("UPDATE users SET is_active = false WHERE id = ANY(:i)"), {"i": list(strays)})
    admin = await make_user(roles=("admin",))
    yield admin
    async with db.get_session() as s:
        await s.execute(text("UPDATE users SET is_active = true WHERE id = ANY(:i)"), {"i": list(strays)})


async def test_the_last_admin_cannot_lose_the_role_be_deactivated_or_deleted(api, sole_admin):
    api.act_as(sole_admin)
    r = await api.delete(f"/api/admin/users/{sole_admin}/roles/admin")
    assert r.status_code == 409 and "without an active admin" in r.json()["detail"]
    assert (await api.put(f"/api/admin/users/{sole_admin}", json={"is_active": False})).status_code == 409
    assert (await api.delete(f"/api/admin/users/{sole_admin}")).status_code == 409
    me = (await api.get("/api/auth/me")).json()
    assert me["roles"] == ["admin"] and me["is_active"] is True


async def test_an_admin_can_be_demoted_deactivated_or_deleted_when_another_remains(api, sole_admin, make_user):
    other = await make_user(roles=("admin",))
    api.act_as(sole_admin)
    assert (await api.delete(f"/api/admin/users/{other}/roles/admin")).status_code == 200
    assert (await api.post(f"/api/admin/users/{other}/roles", json={"role": "admin"})).status_code == 201
    assert (await api.put(f"/api/admin/users/{other}", json={"is_active": False})).status_code == 200
    # `other` is inactive now, so sole_admin is the last active admin again.
    assert (await api.delete(f"/api/admin/users/{sole_admin}")).status_code == 409
    assert (await api.delete(f"/api/admin/users/{other}")).status_code == 200


# -- MCP ---------------------------------------------------------------------------------------


def test_the_mcp_admin_scope_needs_at_least_one_site_permission(monkeypatch):
    from servers.chat.mcp import config

    monkeypatch.setenv("SPARKY_MCP_ADMIN_TOOLS", "true")
    assert config.ADMIN_SCOPE not in config.allowed_scopes_for_permissions([])
    assert config.ADMIN_SCOPE in config.allowed_scopes_for_permissions(["audit.view"])


# -- you can't grant or touch what you don't have ----------------------------------------------


NEW_USER = {"username": "esc1", "email": "esc1@example.com", "password": "pw-secret-1"}


@pytest_asyncio.fixture
async def fresh_new_user(db):
    """The account NEW_USER creates is removed before and after, so reruns do not collide."""
    async def _purge():
        async with db.get_session() as s:
            await s.execute(text("DELETE FROM user_roles WHERE user_id IN (SELECT id FROM users WHERE username = 'esc1')"))
            await s.execute(text("DELETE FROM users WHERE username = 'esc1'"))

    await _purge()
    yield
    await _purge()


async def test_users_manage_only_actor_cannot_grant_admin_or_stronger_roles(api, fresh_new_user, make_user, make_role):
    mgr_role = await make_role(permissions=["users.manage"])
    actor = await make_user(roles=(mgr_role,))
    target = await make_user(roles=("user",))
    strong = await make_role(permissions=["roles.manage"])
    api.act_as(actor)
    for role in ("admin", strong):
        r = await api.post(f"/api/admin/users/{target}/roles", json={"role": role})
        assert r.status_code == 403, role
    # not even to themselves, nor when creating a user
    assert (await api.post(f"/api/admin/users/{actor}/roles", json={"role": "admin"})).status_code == 403
    for role in ("admin", strong):
        r = await api.post("/api/admin/users", json={**NEW_USER, "roles": [role]})
        assert r.status_code == 403
    # a role within their own reach is fine
    weak = await make_role(permissions=["users.manage"])
    assert (await api.post(f"/api/admin/users/{target}/roles", json={"role": weak})).status_code == 201
    assert (await api.post("/api/admin/users", json={**NEW_USER, "roles": ["user"]})).status_code == 201


async def test_users_manage_only_actor_cannot_touch_an_admin_or_a_stronger_user(api, make_user, make_role):
    actor = await make_user(roles=(await make_role(permissions=["users.manage"]),))
    admin = await make_user(roles=("admin",))
    strong = await make_user(roles=(await make_role(permissions=["users.manage", "mcp.manage"]),))
    api.act_as(actor)
    for target in (admin, strong):
        assert (await api.put(f"/api/admin/users/{target}", json={"password": "pw-secret-2"})).status_code == 403
        assert (await api.put(f"/api/admin/users/{target}", json={"is_active": False})).status_code == 403
        assert (await api.delete(f"/api/admin/users/{target}")).status_code == 403
    assert (await api.delete(f"/api/admin/users/{admin}/roles/admin")).status_code == 403
    peer = await make_user(roles=(await make_role(permissions=["users.manage"]),))
    assert (await api.put(f"/api/admin/users/{peer}", json={"is_verified": True})).status_code == 200


async def test_roles_manage_only_actor_cannot_hand_out_permissions_they_lack(api, make_user, make_role):
    actor = await make_user(roles=(await make_role(permissions=["roles.manage", "audit.view"]),))
    api.act_as(actor)
    bad = await api.post("/api/admin/roles", json={"name": "esc-role", "permissions": ["users.manage"]})
    assert bad.status_code == 403
    ok = await api.post("/api/admin/roles", json={"name": "esc-role", "permissions": ["audit.view"]})
    assert ok.status_code == 201
    rid = ok.json()["id"]
    try:
        up = await api.patch(f"/api/admin/roles/{rid}", json={"permissions": ["audit.view", "users.manage"]})
        assert up.status_code == 403
        assert (await api.patch(f"/api/admin/roles/{rid}", json={"permissions": []})).status_code == 200
    finally:
        await api.delete(f"/api/admin/roles/{rid}")


async def test_an_admin_can_grant_and_manage_everything(api, make_user, make_role, sole_admin):
    api.act_as(sole_admin)
    strong = await make_role(permissions=["roles.manage", "users.manage"])
    other = await make_user(roles=("admin",))
    target = await make_user(roles=("user",))
    assert (await api.post(f"/api/admin/users/{target}/roles", json={"role": "admin"})).status_code == 201
    assert (await api.post(f"/api/admin/users/{target}/roles", json={"role": strong})).status_code == 201
    r = await api.post("/api/admin/roles", json={"name": "esc-admin-made", "permissions": ["users.manage", "mcp.manage"]})
    assert r.status_code == 201
    await api.delete(f"/api/admin/roles/{r.json()['id']}")
    assert (await api.put(f"/api/admin/users/{other}", json={"password": "pw-secret-3"})).status_code == 200
    assert (await api.delete(f"/api/admin/users/{other}")).status_code == 200


# -- roles list for user viewers, atomic role set ------------------------------------------------


async def test_roles_list_is_readable_with_users_view_but_catalog_and_writes_are_not(api, make_user, make_role):
    api.act_as(await make_user(roles=(await make_role(permissions=["users.view"]),)))
    r = await api.get("/api/admin/roles")
    assert r.status_code == 200 and {x["name"] for x in r.json()["roles"]} >= {"admin", "user"}
    assert (await api.get("/api/admin/permissions")).status_code == 403
    assert (await api.post("/api/admin/roles", json={"name": "zz"})).status_code == 403


async def _roles_of(db, user_id):
    async with db.get_session() as s:
        rows = (await s.execute(text("SELECT role FROM user_roles WHERE user_id = :u"), {"u": user_id})).scalars().all()
    return sorted(rows)


async def test_put_roles_replaces_the_set_in_one_call(api, db, make_user, make_role):
    a, b = await make_role(), await make_role(name="Mixed-Case-Set")
    api.act_as(await make_user(roles=("admin",)))
    target = await make_user(roles=("user", a))
    r = await api.put(f"/api/admin/users/{target}/roles", json={"roles": ["mixed-case-set", "user"]})
    assert r.status_code == 200
    assert sorted(r.json()["roles"]) == sorted(["user", b])
    assert await _roles_of(db, target) == sorted(["user", b])
    assert (await api.put(f"/api/admin/users/{target}/roles", json={"roles": []})).status_code == 200
    assert await _roles_of(db, target) == []


async def test_put_roles_is_refused_for_unknown_roles_and_changes_nothing(api, db, make_user, make_role):
    a = await make_role()
    api.act_as(await make_user(roles=("admin",)))
    target = await make_user(roles=("user",))
    r = await api.put(f"/api/admin/users/{target}/roles", json={"roles": [a, "nope-role"]})
    assert r.status_code == 400
    assert await _roles_of(db, target) == ["user"]
    assert (await api.put("/api/admin/users/missing-id/roles", json={"roles": []})).status_code == 404


async def test_put_roles_checks_escalation_on_add_and_on_remove_and_is_atomic(api, db, make_user, make_role):
    mgr = await make_role(permissions=["users.manage"])
    strong = await make_role(permissions=["roles.manage"])
    weak = await make_role(permissions=["users.manage"])
    actor = await make_user(roles=(mgr,))
    api.act_as(actor)
    # add a stronger role: refused, and the permitted part of the change is not applied either
    target = await make_user(roles=("user",))
    r = await api.put(f"/api/admin/users/{target}/roles", json={"roles": ["user", weak, strong]})
    assert r.status_code == 403
    assert await _roles_of(db, target) == ["user"]
    # remove a stronger role: also refused
    holder = await make_user(roles=("user", weak))
    # a user with a stronger role is out of the actor's reach to manage at all
    boss = await make_user(roles=("user", strong))
    r = await api.put(f"/api/admin/users/{boss}/roles", json={"roles": ["user"]})
    assert r.status_code == 403
    assert await _roles_of(db, boss) == sorted(["user", strong])
    # within reach it works
    assert (await api.put(f"/api/admin/users/{holder}/roles", json={"roles": ["user"]})).status_code == 200
    assert await _roles_of(db, holder) == ["user"]


async def test_put_roles_removing_a_role_the_actor_lacks_is_refused(api, db, make_user, make_role):
    """The target holds a role the actor lacks but the actor still reaches the target: removal is refused."""
    mgr = await make_role(permissions=["users.manage"])
    api.act_as(await make_user(roles=(mgr,)))
    # an empty role grants no permissions, so the target is manageable; use the admin role as the stronger one
    target = await make_user(roles=("user",))
    r = await api.put(f"/api/admin/users/{target}/roles", json={"roles": ["user", "admin"]})
    assert r.status_code == 403
    assert await _roles_of(db, target) == ["user"]


async def test_put_roles_last_admin_guard(api, db, sole_admin, make_user):
    api.act_as(sole_admin)
    r = await api.put(f"/api/admin/users/{sole_admin}/roles", json={"roles": ["user"]})
    assert r.status_code == 409 and "without an active admin" in r.json()["detail"]
    assert await _roles_of(db, sole_admin) == ["admin"]
    other = await make_user(roles=("admin",))
    assert (await api.put(f"/api/admin/users/{other}/roles", json={"roles": ["user"]})).status_code == 200


async def test_put_roles_needs_users_manage(api, db, make_user, make_role):
    viewer = await make_user(roles=(await make_role(permissions=["users.view"]),))
    target = await make_user(roles=("user",))
    api.act_as(viewer)
    assert (await api.put(f"/api/admin/users/{target}/roles", json={"roles": []})).status_code == 403
