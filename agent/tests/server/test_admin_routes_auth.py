"""Every /api/admin route requires authentication AND the matching site permission."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user, get_db
from servers.chat.chat_server import app
from servers.chat.routes import admin as admin_routes

ROUTES = [
    ("GET", "/api/admin/env", None),
    ("PUT", "/api/admin/env/SPARKY_TEST_KEY", {"value": "x"}),
    ("GET", "/api/admin/system", None),
    ("GET", "/api/admin/tool_cache_status", None),
    ("POST", "/api/admin/servers/foo/reload", None),
    ("GET", "/api/admin/mcp/servers", None),
    ("POST", "/api/admin/mcp/reload", None),
    ("GET", "/api/admin/skills", None),
    ("POST", "/api/admin/skills", {"name": "x", "description": "x. y.", "body": "z"}),
    ("PATCH", "/api/admin/skills/built-in/deep-dive", {"enabled": False}),
    ("DELETE", "/api/admin/skills/server/x", None),
]


def _user():
    return MagicMock(id="u1", is_active=True)


@pytest.fixture
def client():
    async def _db():
        yield object()

    app.dependency_overrides[get_db] = _db
    # these tests check permissions only: the skills routes must not reach a database
    skills = MagicMock(admin_list=AsyncMock(return_value=[]))
    with patch("servers.chat.routes.admin._skills_service", new=AsyncMock(return_value=skills)):
        yield TestClient(app)
    app.dependency_overrides.clear()


def _as_user(roles):
    """Sign in as a user whose roles are ``roles`` (admin: every permission, else none)."""
    from services.permissions import ALL_SITE_PERMISSIONS

    app.dependency_overrides[get_current_user] = lambda: _user()
    granted = set(ALL_SITE_PERMISSIONS) if "admin" in roles else set()
    return _with_permissions(granted)


def _with_permissions(granted):
    app.dependency_overrides[get_current_user] = lambda: _user()
    return patch(
        "services.permissions.resolve_site_permissions", new=AsyncMock(return_value=set(granted))
    )


@pytest.mark.parametrize("method,path,body", ROUTES, ids=[r[1] for r in ROUTES])
def test_unauthenticated_is_rejected(client, method, path, body):
    resp = client.request(method, path, json=body)
    assert resp.status_code in (401, 403)


@pytest.mark.parametrize("method,path,body", ROUTES, ids=[r[1] for r in ROUTES])
def test_non_admin_gets_403(client, method, path, body):
    with _as_user(["user"]):
        resp = client.request(method, path, json=body)
    assert resp.status_code == 403
    assert "Insufficient permissions" in resp.text


def test_admin_reaches_env_handlers(client):
    with _as_user(["admin"]):
        assert client.get("/api/admin/env").status_code == 200
        put = client.put("/api/admin/env/SPARKY_TEST_KEY", json={"value": "x"})
        assert put.status_code == 200
        blocked = client.put("/api/admin/env/jwt_secret_key", json={"value": "x"})
        assert blocked.status_code == 403
    import os

    assert os.environ.pop("SPARKY_TEST_KEY") == "x"


def test_admin_reaches_other_handlers(client):
    with _as_user(["admin"]):
        assert client.get("/api/admin/tool_cache_status").status_code == 200
        with patch.object(
            admin_routes, "_reload_all_toolchains", new=AsyncMock(return_value=0)
        ):
            assert client.post("/api/admin/servers/foo/reload").status_code == 200
        with patch.object(admin_routes, "PSUTIL_AVAILABLE", False):
            # handler reached (503 comes from the handler body, not the guard)
            assert client.get("/api/admin/system").status_code in (200, 503)


EXPECTED = {
    "/api/admin/env": "settings.manage",
    "/api/admin/system": "system.view",
    "/api/admin/tool_cache_status": "system.view",
    "/api/admin/servers/foo/reload": "mcp.manage",
    "/api/admin/mcp/servers": "mcp.manage",
    "/api/admin/mcp/reload": "mcp.manage",
    "/api/admin/skills": "skills.manage",
}


@pytest.mark.parametrize("path,perm", EXPECTED.items())
def test_a_matching_permission_is_enough_and_a_different_one_is_not(client, path, perm):
    other = "audit.view"
    method = "POST" if path.endswith("reload") else "GET"
    with _with_permissions({other}):
        assert client.request(method, path).status_code == 403
    with _with_permissions({perm}):
        assert client.request(method, path).status_code != 403


def test_permission_is_resolved_once_per_request(client):
    calls = AsyncMock(return_value={"settings.manage"})
    app.dependency_overrides[get_current_user] = lambda: _user()
    with patch("services.permissions.resolve_site_permissions", new=calls):
        assert client.get("/api/admin/env").status_code == 200
    assert calls.await_count == 1


def test_every_admin_route_is_guarded():
    """Guard test: a new admin route without auth + a site permission fails here."""
    from servers.chat.routes import roles as roles_routes
    from servers.chat.routes import user_management as um_routes

    routes = [
        r
        for module in (admin_routes, roles_routes, um_routes)
        for r in module.router.routes
        if hasattr(r, "endpoint")
    ]
    assert len(routes) >= len(ROUTES)
    for route in routes:
        required = [
            d.call.required_permissions
            for d in route.dependant.dependencies
            if hasattr(d.call, "required_permissions")
        ]
        assert len(required) == 1 and required[0], f"{route.path} is not permission-gated"
