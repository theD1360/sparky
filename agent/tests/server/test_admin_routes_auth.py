"""Every /api/admin route requires authentication AND the admin role."""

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
    yield TestClient(app)
    app.dependency_overrides.clear()


def _as_user(roles):
    app.dependency_overrides[get_current_user] = lambda: _user()
    svc = MagicMock(get_user_roles=AsyncMock(return_value=roles))
    return patch(
        "services.user_management_service.UserManagementService", return_value=svc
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


def test_every_admin_route_is_guarded():
    """Guard test: a new admin route without auth + admin role fails here."""
    import inspect

    routes = [r for r in admin_routes.router.routes if hasattr(r, "endpoint")]
    assert len(routes) >= len(ROUTES)
    for route in routes:
        deps = {d.call for d in route.dependant.dependencies}
        assert get_current_user in deps or any(
            getattr(c, "__name__", "") == "get_current_active_user" for c in deps
        ), f"{route.path} has no auth dependency"
        # require_admin wraps the handler with functools.wraps -> __wrapped__ set
        wrapped = inspect.unwrap(route.endpoint)
        assert wrapped is not route.endpoint, f"{route.path} is missing @require_admin"
        assert "admin" in str(
            [c.cell_contents for c in (route.endpoint.__closure__ or []) if _is_str(c)]
        ), f"{route.path} is not admin-gated"


def _is_str(cell):
    try:
        return isinstance(cell.cell_contents, (str, tuple))
    except ValueError:
        return False
