"""GET /api/auth/me returns the member-since and last-login dates, and nothing sensitive."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_active_user, get_db
from servers.chat.chat_server import app


@pytest.fixture
def client():
    async def _db():
        yield object()

    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _me(client, **overrides):
    user = MagicMock(
        id="u1",
        username="alice",
        email="alice@example.com",
        is_active=True,
        is_verified=True,
        created_at=datetime(2026, 1, 2, 3, 4, 5),
        last_login=datetime(2026, 12, 4, 18, 30, 0),
        password_hash="secret-hash",
    )
    for key, value in overrides.items():
        setattr(user, key, value)
    app.dependency_overrides[get_current_active_user] = lambda: user
    service = MagicMock(get_user_roles=AsyncMock(return_value=["user"]))
    with patch("servers.chat.routes.auth.UserManagementService", return_value=service), patch(
        "services.permissions.resolve_site_permissions",
        new=AsyncMock(return_value={"users.view", "mcp.manage"}),
    ):
        return client.get("/api/auth/me")


def test_me_includes_created_at_and_last_login_as_utc_iso_strings(client):
    resp = _me(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["created_at"] == "2026-01-02T03:04:05+00:00"
    assert body["last_login"] == "2026-12-04T18:30:00+00:00"


def test_me_last_login_is_null_for_a_user_who_never_logged_in(client):
    body = _me(client, last_login=None).json()
    assert body["last_login"] is None
    assert body["created_at"] == "2026-01-02T03:04:05+00:00"


def test_me_exposes_only_the_documented_fields(client):
    body = _me(client).json()
    assert set(body) == {
        "id",
        "username",
        "email",
        "is_active",
        "is_verified",
        "roles",
        "permissions",
        "created_at",
        "last_login",
    }


def test_me_returns_effective_site_permissions_and_keeps_roles():
    async def _db():
        yield object()

    app.dependency_overrides[get_db] = _db
    try:
        body = _me(TestClient(app)).json()
    finally:
        app.dependency_overrides.clear()
    assert body["roles"] == ["user"]
    assert body["permissions"] == ["mcp.manage", "users.view"]
