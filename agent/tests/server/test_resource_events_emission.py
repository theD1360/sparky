"""Each mutation route emits exactly the expected resource event after success, none on failure."""

from __future__ import annotations

import datetime
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user, get_db
from servers.chat import chat_server
from servers.chat.chat_server import app
from servers.chat.routes import admin as admin_routes
from servers.chat.routes import user as user_routes
from servers.chat.routes.user import UpdateChatLearningRequest, UpdateChatSpeakerRequest, UpdateChatModelRequest, UpdateChatNameRequest, UserMCPServerDefinition

BOB = MagicMock(id="bob")

pytestmark = pytest.mark.usefixtures("public_dns")


def seen(published):
    return [(e.resource, e.action, e.id, e.scope, e.user_id) for e in published]


# --- chat routes (user scope) ----------------------------------------------------------


def _svc(*, owns=True, result=True, raises=None):
    svc = MagicMock()
    svc.user_owns_chat = AsyncMock(return_value=owns)
    svc.get_chat = AsyncMock(return_value=MagicMock(properties={"user_id": "bob" if owns else "carol"}))
    node = MagicMock(updated_at=None, properties={})
    for name in ("rename_chat", "archive_chat", "unarchive_chat", "set_chat_model", "set_chat_learning", "set_chat_speaker"):
        m = AsyncMock(return_value=node if result else None)
        if raises:
            m.side_effect = raises
        setattr(svc, name, m)
    svc.delete_chat = AsyncMock(return_value=[] if result else None)
    if raises:
        svc.delete_chat.side_effect = raises
    return svc


def _chat_patches(svc, stack):
    stack.enter_context(patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())))
    stack.enter_context(patch.object(user_routes, "ChatService", return_value=svc))
    stack.enter_context(patch("knowledge_graph.retention.purge_chat", new=AsyncMock()))
    cm = MagicMock(set_chat_model=AsyncMock(), evict_chat=AsyncMock())
    stack.enter_context(patch.object(user_routes, "_get_connection_manager", new=AsyncMock(return_value=cm)))
    stack.enter_context(patch.object(user_routes, "is_allowed_model", return_value=True))


CHAT_CALLS = {
    "rename": (lambda uid="bob": user_routes.update_chat_name(uid, "c1", UpdateChatNameRequest(chat_name="x"), BOB), "updated"),
    "model": (lambda uid="bob": user_routes.update_chat_model(uid, "c1", UpdateChatModelRequest(model="m"), BOB), "updated"),
    "speaker": (lambda uid="bob": user_routes.update_chat_speaker(uid, "c1", UpdateChatSpeakerRequest(speaker="Claude"), BOB), "updated"),
    "learning": (lambda uid="bob": user_routes.update_chat_learning(uid, "c1", UpdateChatLearningRequest(enabled=False), BOB), "updated"),
    "archive": (lambda uid="bob": user_routes.archive_chat(uid, "c1", BOB), "archived"),
    "unarchive": (lambda uid="bob": user_routes.unarchive_chat(uid, "c1", BOB), "unarchived"),
    "delete": (lambda uid="bob": user_routes.delete_chat(uid, "c1", BOB), "deleted"),
}


@pytest.mark.parametrize("name", CHAT_CALLS)
async def test_chat_route_emits_after_success(name, published_resource_events):
    call, action = CHAT_CALLS[name]
    with ExitStack() as stack:
        _chat_patches(_svc(), stack)
        await call()
    assert seen(published_resource_events) == [("chat", action, "c1", "user", "bob")]


@pytest.mark.parametrize("name", CHAT_CALLS)
async def test_chat_route_emits_nothing_when_not_found(name, published_resource_events):
    call, _ = CHAT_CALLS[name]
    with ExitStack() as stack:
        _chat_patches(_svc(result=False), stack)
        with pytest.raises(HTTPException) as exc:
            await call()
    assert exc.value.status_code == 404
    assert published_resource_events == []


@pytest.mark.parametrize("name", CHAT_CALLS)
async def test_chat_route_emits_nothing_for_non_owner(name, published_resource_events):
    call, _ = CHAT_CALLS[name]
    with ExitStack() as stack:
        _chat_patches(_svc(owns=False), stack)
        with pytest.raises(HTTPException) as exc:
            await call()
    assert exc.value.status_code in (403, 404)
    assert published_resource_events == []


@pytest.mark.parametrize("name", CHAT_CALLS)
async def test_chat_route_emits_nothing_on_wrong_user(name, published_resource_events):
    call, _ = CHAT_CALLS[name]
    with ExitStack() as stack:
        _chat_patches(_svc(), stack)
        with pytest.raises(HTTPException) as exc:
            await call("alice")
    assert exc.value.status_code == 403
    assert published_resource_events == []


@pytest.mark.parametrize("name", CHAT_CALLS)
async def test_chat_route_emits_nothing_on_server_error(name, published_resource_events):
    call, _ = CHAT_CALLS[name]
    with ExitStack() as stack:
        _chat_patches(_svc(raises=RuntimeError("db down")), stack)
        with pytest.raises(HTTPException) as exc:
            await call()
    assert exc.value.status_code == 500
    assert published_resource_events == []


# --- per-user MCP servers (user scope) -----------------------------------------------------


class FakePrefs:
    def __init__(self, extras):
        self.extras = extras

    async def get_user_preference(self, user_id, key, default):
        return self.extras

    async def set_user_preference(self, user_id, key, value):
        self.extras = value


def _mcp_patches(stack, extras=None, reload_error=None):
    prefs = FakePrefs(extras if extras is not None else [])
    stack.enter_context(patch.object(user_routes, "_ensure_db", new=AsyncMock(return_value=object())))
    stack.enter_context(patch.object(user_routes, "UserService", return_value=prefs))
    stack.enter_context(patch.object(user_routes, "system_server_names", return_value={"sys"}))
    cm = MagicMock(reload_tools_for_user=AsyncMock(return_value=(3, reload_error)))
    stack.enter_context(patch.object(user_routes, "_get_connection_manager", new=AsyncMock(return_value=cm)))
    return prefs


DEF = UserMCPServerDefinition(name="mine", url="https://example.com/mcp", bearerToken="tok-secret")
EXISTING = [{"name": "mine", "url": "https://example.com/mcp"}]


async def test_user_mcp_create_update_delete_reload(published_resource_events):
    with ExitStack() as stack:
        _mcp_patches(stack)
        await user_routes.create_user_mcp_server("bob", DEF, BOB)
    with ExitStack() as stack:
        _mcp_patches(stack, EXISTING)
        await user_routes.update_user_mcp_server("bob", "mine", DEF, BOB)
    with ExitStack() as stack:
        _mcp_patches(stack, EXISTING)
        await user_routes.delete_user_mcp_server("bob", "mine", BOB)
    with ExitStack() as stack:
        _mcp_patches(stack)
        await user_routes.reload_user_mcp("bob", BOB)
    assert seen(published_resource_events) == [
        ("mcp_server", "created", "mine", "user", "bob"),
        ("mcp_server", "updated", "mine", "user", "bob"),
        ("mcp_server", "deleted", "mine", "user", "bob"),
        ("mcp_server", "reloaded", None, "user", "bob"),
        ("tool_cache", "reloaded", None, "user", "bob"),
    ]
    # Names only, never the definition or the token.
    assert "tok-secret" not in repr([e.model_dump() for e in published_resource_events])


@pytest.mark.parametrize(
    "call,extras,code",
    [
        (lambda: user_routes.create_user_mcp_server("bob", DEF, BOB), EXISTING, 409),
        (lambda: user_routes.create_user_mcp_server("bob", UserMCPServerDefinition(name="sys", url="https://x"), BOB), [], 403),
        (lambda: user_routes.create_user_mcp_server("bob", UserMCPServerDefinition(name="n"), BOB), [], 400),
        (lambda: user_routes.create_user_mcp_server("alice", DEF, BOB), [], 403),
        (lambda: user_routes.update_user_mcp_server("bob", "missing", DEF, BOB), [], 404),
        (lambda: user_routes.update_user_mcp_server("bob", "sys", DEF, BOB), [], 403),
        (lambda: user_routes.delete_user_mcp_server("bob", "missing", BOB), [], 404),
        (lambda: user_routes.delete_user_mcp_server("bob", "sys", BOB), [], 403),
    ],
)
async def test_user_mcp_failures_emit_nothing(call, extras, code, published_resource_events):
    with ExitStack() as stack:
        _mcp_patches(stack, extras)
        with pytest.raises(HTTPException) as exc:
            await call()
    assert exc.value.status_code == code
    assert published_resource_events == []


async def test_user_mcp_reload_failure_emits_nothing(published_resource_events):
    with ExitStack() as stack:
        _mcp_patches(stack, reload_error="boom")
        with pytest.raises(HTTPException):
            await user_routes.reload_user_mcp("bob", BOB)
    assert published_resource_events == []


# --- admin routes (admin scope) ------------------------------------------------------------


@pytest.fixture
def admin_client():
    async def _db():
        yield object()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id="root", is_active=True)
    svc = MagicMock(get_user_roles=AsyncMock(return_value=["admin"]))
    from services.permissions import ALL_SITE_PERMISSIONS

    with patch("services.user_management_service.UserManagementService", return_value=svc), patch(
        "services.permissions.resolve_site_permissions",
        new=AsyncMock(return_value=set(ALL_SITE_PERMISSIONS)),
    ):
        yield TestClient(app)
    app.dependency_overrides.clear()


def _mcp_config(existing=("srv",), saved=None, disabled_raises=False, deleted=True):
    cfg = MagicMock()
    cfg.list_server_definitions.return_value = [{"name": n} for n in existing]
    cfg.upsert_server.return_value = saved or {"url": "https://x"}
    if disabled_raises:
        cfg.set_server_disabled.side_effect = KeyError("srv")
    else:
        cfg.set_server_disabled.return_value = {"name": "srv", "disabled": True}
    cfg.delete_server.return_value = deleted
    return cfg


ADMIN_MCP_OK = [
    ("POST", "/api/admin/mcp/servers", {"name": "new", "url": "https://x"}, "created", "new"),
    ("PUT", "/api/admin/mcp/servers/srv", {"url": "https://x"}, "updated", "srv"),
    ("PATCH", "/api/admin/mcp/servers/srv/disabled", {"disabled": True}, "updated", "srv"),
    ("DELETE", "/api/admin/mcp/servers/srv", None, "deleted", "srv"),
    ("POST", "/api/admin/mcp/reload", None, "reloaded", None),
    ("POST", "/api/admin/servers/srv/reload", None, "reloaded", "srv"),
]


@pytest.mark.parametrize("method,path,body,action,ident", ADMIN_MCP_OK, ids=[a[1] + a[0] for a in ADMIN_MCP_OK])
def test_admin_mcp_routes_emit_admin_scope_events(admin_client, published_resource_events, method, path, body, action, ident):
    with patch("badmcp.config.MCPConfig", return_value=_mcp_config()), patch.object(
        admin_routes, "_reload_all_toolchains", new=AsyncMock(return_value=1)
    ):
        resp = admin_client.request(method, path, json=body)
    assert resp.status_code in (200, 201), resp.text
    assert seen(published_resource_events) == [
        ("mcp_server", action, ident, "admin", None),
        ("tool_cache", "reloaded", None, "admin", None),
    ]


ADMIN_MCP_FAIL = [
    ("POST", "/api/admin/mcp/servers", {"name": "srv", "url": "https://x"}, 409),  # exists
    ("POST", "/api/admin/mcp/servers", {"name": "", "url": "https://x"}, 400),
    ("POST", "/api/admin/mcp/servers", {"name": "n"}, 400),
    ("PUT", "/api/admin/mcp/servers/nope", {"url": "https://x"}, 404),
    ("DELETE", "/api/admin/mcp/servers/nope", None, 404),
]


@pytest.mark.parametrize("method,path,body,code", ADMIN_MCP_FAIL)
def test_admin_mcp_failures_emit_nothing(admin_client, published_resource_events, method, path, body, code):
    cfg = _mcp_config(deleted=False)
    with patch("badmcp.config.MCPConfig", return_value=cfg), patch.object(
        admin_routes, "_reload_all_toolchains", new=AsyncMock(return_value=1)
    ):
        resp = admin_client.request(method, path, json=body)
    assert resp.status_code == code
    assert published_resource_events == []


@pytest.mark.parametrize("method,path,body,action,ident", ADMIN_MCP_OK[:4], ids=[a[1] + a[0] for a in ADMIN_MCP_OK[:4]])
def test_reload_failure_after_a_write_still_announces_the_server_but_not_the_tool_cache(admin_client, published_resource_events, method, path, body, action, ident):
    with patch("badmcp.config.MCPConfig", return_value=_mcp_config()), patch.object(
        admin_routes, "_reload_all_toolchains", new=AsyncMock(side_effect=RuntimeError("x"))
    ):
        with pytest.raises(RuntimeError):
            admin_client.request(method, path, json=body)
    assert seen(published_resource_events) == [("mcp_server", action, ident, "admin", None)]


def test_admin_disable_unknown_server_and_reload_error_emit_nothing(admin_client, published_resource_events):
    with patch("badmcp.config.MCPConfig", return_value=_mcp_config(disabled_raises=True)), patch.object(
        admin_routes, "_reload_all_toolchains", new=AsyncMock(side_effect=RuntimeError("x"))
    ):
        assert admin_client.patch("/api/admin/mcp/servers/srv/disabled", json={"disabled": True}).status_code == 404
        assert admin_client.post("/api/admin/servers/srv/reload").status_code == 500
    assert published_resource_events == []


def test_admin_env_put_announces_the_key_never_the_value(admin_client, published_resource_events, monkeypatch):
    monkeypatch.delenv("SPARKY_EVT_KEY", raising=False)
    resp = admin_client.put("/api/admin/env/SPARKY_EVT_KEY", json={"value": "hunter2-value"})
    assert resp.status_code == 200
    import os

    os.environ.pop("SPARKY_EVT_KEY", None)
    assert seen(published_resource_events) == [("env", "updated", "SPARKY_EVT_KEY", "admin", None)]
    assert "hunter2" not in repr([e.model_dump() for e in published_resource_events])


def test_admin_env_put_of_a_sensitive_key_emits_nothing(admin_client, published_resource_events):
    assert admin_client.put("/api/admin/env/GEMINI_API_KEY", json={"value": "x"}).status_code == 403
    assert published_resource_events == []


# --- admin user management ---------------------------------------------------------------


def _user(uid="u1"):
    now = datetime.datetime(2026, 1, 1)
    return SimpleNamespace(
        id=uid, username="n", email="e@example.com", is_active=True, is_verified=True,
        created_at=now, updated_at=now, last_login=None,
    )


@pytest.fixture
def um_client(admin_client):
    svc = MagicMock()
    svc.get_user_roles = AsyncMock(return_value=["admin"])
    svc.create_user = AsyncMock(return_value=_user("new1"))
    svc.update_user = AsyncMock(return_value=_user("u1"))
    svc.delete_user = AsyncMock(return_value=True)
    svc.assign_role = AsyncMock(return_value=True)
    svc.remove_role = AsyncMock(return_value=True)
    svc.is_active_admin = AsyncMock(return_value=False)
    svc.count_other_active_admins = AsyncMock(return_value=1)
    with patch("servers.chat.routes.user_management.UserManagementService", return_value=svc), patch(
        "servers.chat.routes.user_management.ensure_can_grant", new=AsyncMock()
    ), patch(
        "servers.chat.routes.user_management.ensure_can_manage", new=AsyncMock()
    ), patch("services.teams.refuse_if_last_team_owner", new=AsyncMock()), patch(
        "services.teams.delete_solo_teams", new=AsyncMock()
    ), patch(
        "servers.chat.routes.user_management._canonical_site_roles",
        new=AsyncMock(side_effect=lambda db, names: list(names)),
    ), patch(
        "servers.chat.routes.user_management._list_chat_ids", new=AsyncMock(return_value=[])
    ), patch("servers.chat.routes.user_management._purge_deleted_user", new=AsyncMock()), patch(
        "services.user_management_service.UserManagementService", return_value=svc
    ):
        yield admin_client, svc


CREATE = {"username": "n", "email": "e@example.com", "password": "pw-secret"}


def test_user_create_update_delete_events(um_client, published_resource_events):
    client, _ = um_client
    assert client.post("/api/admin/users", json=CREATE).status_code == 201
    assert client.put("/api/admin/users/u1", json={"username": "other"}).status_code == 200
    assert client.delete("/api/admin/users/u1").status_code == 200
    assert seen(published_resource_events) == [
        ("user", "created", "new1", "admin", None),
        ("user", "updated", "u1", "admin", None),  # no status change: admins only
        ("user", "deleted", "u1", "admin", None),
    ]


def test_status_change_also_notifies_the_affected_user(um_client, published_resource_events):
    client, _ = um_client
    assert client.put("/api/admin/users/u1", json={"is_active": False}).status_code == 200
    assert seen(published_resource_events) == [
        ("user", "updated", "u1", "admin", None),
        ("user", "updated", "u1", "user", "u1"),
    ]
    assert "pw" not in repr([e.model_dump() for e in published_resource_events])


def test_role_changes_notify_admins_and_the_affected_user(um_client, published_resource_events):
    client, _ = um_client
    assert client.post("/api/admin/users/u1/roles", json={"role": "admin"}).status_code == 201
    assert client.delete("/api/admin/users/u1/roles/admin").status_code == 200
    both = [("user", "updated", "u1", "admin", None), ("user", "updated", "u1", "user", "u1")]
    assert seen(published_resource_events) == both + both


def _manager_with(user_id, roles):
    m = chat_server.ConnectionManager()
    m.connect(user_id, object(), roles=roles, authenticated=True)
    return m


def test_role_assign_and_remove_update_the_cached_roles_immediately(um_client):
    client, svc = um_client
    m = _manager_with("u1", ["user"])
    u1_roles = {"v": ["user", "admin"]}
    # The acting admin ("root") keeps admin; u1's roles are what the test changes.
    svc.get_user_roles = AsyncMock(
        side_effect=lambda uid: ["admin"] if uid == "root" else u1_roles["v"]
    )
    with patch.object(chat_server, "_connection_manager", m):
        assert client.post("/api/admin/users/u1/roles", json={"role": "admin"}).status_code == 201
        assert m.user_roles["u1"] == {"user", "admin"}
        u1_roles["v"] = ["user"]
        assert client.delete("/api/admin/users/u1/roles/admin").status_code == 200
        assert m.user_roles["u1"] == {"user"}


def test_deactivate_and_delete_revoke_cached_roles(um_client):
    client, svc = um_client
    m = _manager_with("u1", ["admin"])
    with patch.object(chat_server, "_connection_manager", m):
        assert client.put("/api/admin/users/u1", json={"is_active": False}).status_code == 200
        assert m.user_roles["u1"] == set()
        m.user_roles["u1"] = {"admin"}
        assert client.delete("/api/admin/users/u1").status_code == 200
        assert m.user_roles["u1"] == set()


def test_cache_refresh_ignores_users_who_are_not_connected(um_client):
    client, svc = um_client
    m = chat_server.ConnectionManager()
    with patch.object(chat_server, "_connection_manager", m):
        assert client.post("/api/admin/users/u1/roles", json={"role": "admin"}).status_code == 201
    assert m.user_roles == {}


def test_user_management_failures_emit_nothing(um_client, published_resource_events):
    client, svc = um_client
    svc.create_user.return_value = None
    svc.update_user.return_value = None
    svc.delete_user.return_value = False
    svc.assign_role.return_value = False
    svc.remove_role.return_value = False
    assert client.post("/api/admin/users", json=CREATE).status_code == 400
    assert client.put("/api/admin/users/u1", json={"is_active": False}).status_code == 404
    assert client.delete("/api/admin/users/u1").status_code == 404
    assert client.post("/api/admin/users/u1/roles", json={"role": "x"}).status_code == 404
    assert client.delete("/api/admin/users/u1/roles/x").status_code == 404
    assert published_resource_events == []
