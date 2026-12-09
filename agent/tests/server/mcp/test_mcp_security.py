"""Registration abuse limits, consent API contract, scope/role enforcement, audit."""

from __future__ import annotations

from typing import Any

import pytest

from mcp_helpers import (
    REDIRECT,
    authorize_to_pending,
    bearer,
    full_grant,
    pending_id_from,
    pkce_pair,
    register,
    sdk_call,
    web_jwt,
)
from servers.chat.mcp import store
from servers.chat.mcp.tooling import mcp_tool

pytestmark = pytest.mark.integration


@mcp_tool(scope="admin", permission="mcp.manage", name="test_admin_ping", read_only=True)
async def _test_admin_ping() -> dict[str, Any]:
    return {"pong": True}


RPC_HEADERS = {"Accept": "application/json, text/event-stream"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


async def token_for(client_id, user_id, scopes):
    return (
        await store.issue_tokens(
            client_id=client_id,
            user_id=user_id,
            scopes=scopes,
            resource="http://localhost:8001/mcp",
        )
    ).access_token


async def new_client(mcp_app):
    return (await register(mcp_app)).json()["client_id"]


# ------------------------------------------------------------- registration


@pytest.mark.parametrize(
    "uri,ok",
    [
        ("http://localhost:53682/callback", True),
        ("http://127.0.0.1:9/cb", True),
        ("http://[::1]:9/cb", True),
        ("https://claude.ai/api/mcp/auth_callback", True),
        ("https://app.example.com/cb", True),
        ("http://evil.example/cb", False),
        ("http://localhost.evil.example/cb", False),
        ("javascript:alert(1)", False),
        ("myapp://callback", False),
        ("https://app.example.com/cb#frag", False),
        ("https://user:pw@app.example.com/cb", False),
    ],
)
async def test_redirect_uri_allowlist(mcp_app, uri, ok):
    resp = await register(mcp_app, redirect=uri)
    if ok:
        assert resp.status_code == 201, resp.text
    else:
        assert resp.status_code == 400, resp.text
        assert resp.json()["error"] in ("invalid_redirect_uri", "invalid_client_metadata")


async def test_registration_rate_limit_per_ip(mcp_app):
    for _ in range(10):
        assert (await register(mcp_app)).status_code == 201
    limited = await register(mcp_app)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert limited.json()["error"] == "temporarily_unavailable"


async def test_registered_client_name_is_sanitised(mcp_app):
    resp = await register(mcp_app, name="Evil\x00\x1b[31m" + "A" * 300)
    name = resp.json()["client_name"]
    assert "\x00" not in name and "\x1b" not in name and len(name) <= 100


async def test_client_cap_is_enforced(mcp_app, monkeypatch):
    from servers.chat.mcp import config

    monkeypatch.setattr(config, "DCR_MAX_CLIENTS", 2)
    assert (await register(mcp_app)).status_code == 201
    assert (await register(mcp_app)).status_code == 201
    over = await register(mcp_app)
    assert over.status_code == 400


async def test_unused_clients_are_garbage_collected(mcp_app, db):
    from sqlalchemy import text

    old = (await register(mcp_app)).json()["client_id"]
    fresh = (await register(mcp_app)).json()["client_id"]
    async with db.get_session() as s:
        await s.execute(
            text("UPDATE oauth_clients SET created_at = now() - interval '8 days' WHERE client_id = :c"),
            {"c": old},
        )
    assert await store.purge_unused_clients() == 1
    assert await store.load_client(old) is None
    assert await store.load_client(fresh) is not None


# --------------------------------------------------------------- consent API


async def test_pending_description_contract(mcp_app_admin, make_user):
    mcp_app = mcp_app_admin
    user_id = await make_user()
    reg = (await register(mcp_app, name="Claude Code")).json()
    _, challenge = pkce_pair()
    pid = pending_id_from(
        await authorize_to_pending(
            mcp_app,
            reg["client_id"],
            challenge,
            scope="chats:read chats:write config:write admin",
        )
    )
    resp = await mcp_app.get(f"/api/oauth/pending/{pid}", headers=bearer(web_jwt(user_id)))
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"id", "client_name", "client_id", "redirect_host", "scopes", "expires_at"}
    assert body["id"] == pid
    assert body["client_name"] == "Claude Code"
    assert body["client_id"] == reg["client_id"]
    assert body["redirect_host"] == "localhost:53682"
    scopes = {s["name"]: s for s in body["scopes"]}
    assert set(scopes["chats:read"]) >= {"name", "description", "sensitive", "default", "allowed"}
    assert scopes["chats:read"]["default"] and scopes["chats:read"]["allowed"]
    assert scopes["config:write"]["sensitive"] and not scopes["config:write"]["default"]
    assert scopes["admin"]["sensitive"] and scopes["admin"]["allowed"] is False  # not an admin
    admin_view = await mcp_app.get(
        f"/api/oauth/pending/{pid}", headers=bearer(web_jwt(await make_user(roles=("admin",))))
    )
    assert {s["name"]: s for s in admin_view.json()["scopes"]}["admin"]["allowed"] is True


async def test_pending_unknown_is_404_and_needs_a_web_login(mcp_app, make_user):
    user_id = await make_user()
    assert (await mcp_app.get("/api/oauth/pending/nope", headers=bearer(web_jwt(user_id)))).status_code == 404
    assert (await mcp_app.get("/api/oauth/pending/nope")).status_code in (401, 403)
    assert (await mcp_app.get("/api/oauth/pending/nope", headers=bearer("garbage"))).status_code == 401


async def test_expired_pending_is_404(mcp_app, make_user, db):
    from sqlalchemy import text

    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    _, challenge = pkce_pair()
    pid = pending_id_from(await authorize_to_pending(mcp_app, reg["client_id"], challenge))
    async with db.get_session() as s:
        await s.execute(text("UPDATE oauth_pending SET expires_at = now() - interval '1 minute'"))
    resp = await mcp_app.get(f"/api/oauth/pending/{pid}", headers=bearer(web_jwt(user_id)))
    assert resp.status_code == 404
    approve = await mcp_app.post(
        f"/api/oauth/pending/{pid}/approve", json={"scopes": ["chats:read"]}, headers=bearer(web_jwt(user_id))
    )
    assert approve.status_code == 404


async def test_approve_rejects_unrequested_unallowed_and_missing_required_scopes(
    mcp_app_admin, make_user
):
    mcp_app = mcp_app_admin
    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    _, challenge = pkce_pair()
    pid = pending_id_from(
        await authorize_to_pending(mcp_app, reg["client_id"], challenge, scope="chats:read admin")
    )
    jwt = bearer(web_jwt(user_id))
    url = f"/api/oauth/pending/{pid}/approve"
    assert (await mcp_app.post(url, json={"scopes": ["chats:read", "memory"]}, headers=jwt)).status_code == 400
    assert (await mcp_app.post(url, json={"scopes": ["chats:read", "admin"]}, headers=jwt)).status_code == 400
    assert (await mcp_app.post(url, json={"scopes": []}, headers=jwt)).status_code == 400
    # Rejected attempts do not consume the request.
    assert (await mcp_app.post(url, json={"scopes": ["chats:read"]}, headers=jwt)).status_code == 200
    assert (await mcp_app.post(url, json={"scopes": ["chats:read"]}, headers=jwt)).status_code == 404


async def test_connected_apps_list_and_revoke(mcp_app, make_user, published_resource_events):
    alice = await make_user("alice2")
    bob = await make_user("bob2")
    client_id, token_resp, _, _ = await full_grant(mcp_app, alice, name="Claude Code")
    access = token_resp.json()["access_token"]
    assert any(e.resource == "oauth_app" and e.action == "created" and e.user_id == alice
               for e in published_resource_events)

    apps = (await mcp_app.get("/api/oauth/apps", headers=bearer(web_jwt(alice)))).json()["apps"]
    assert len(apps) == 1
    app = apps[0]
    assert set(app) == {"client_id", "client_name", "scopes", "created_at", "last_used_at", "can_teach"}
    assert app["can_teach"] is False
    assert app["client_id"] == client_id and app["client_name"] == "Claude Code"
    assert set(app["scopes"]) == {"chats:read", "chats:write"}
    assert app["created_at"] and app["last_used_at"] is None

    await sdk_call(mcp_app, access, "whoami")
    apps = (await mcp_app.get("/api/oauth/apps", headers=bearer(web_jwt(alice)))).json()["apps"]
    assert apps[0]["last_used_at"] is not None

    # Another user sees nothing and cannot revoke Alice's grant.
    assert (await mcp_app.get("/api/oauth/apps", headers=bearer(web_jwt(bob)))).json() == {"apps": []}
    assert (await mcp_app.delete(f"/api/oauth/apps/{client_id}", headers=bearer(web_jwt(bob)))).json() == {"ok": True}
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(access)})).status_code == 200

    published_resource_events.clear()
    deleted = await mcp_app.delete(f"/api/oauth/apps/{client_id}", headers=bearer(web_jwt(alice)))
    assert deleted.json() == {"ok": True}
    assert any(e.resource == "oauth_app" and e.action == "deleted" and e.id == client_id
               for e in published_resource_events)
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(access)})).status_code == 401
    assert (await mcp_app.get("/api/oauth/apps", headers=bearer(web_jwt(alice)))).json() == {"apps": []}
    refresh = await mcp_app.post(
        "/token",
        data={"grant_type": "refresh_token", "client_id": client_id,
              "refresh_token": token_resp.json()["refresh_token"]},
    )
    assert refresh.status_code == 400


async def test_revoke_endpoint_revokes_the_family(mcp_app, make_user):
    user_id = await make_user()
    client_id, token_resp, _, _ = await full_grant(mcp_app, user_id)
    tokens = token_resp.json()
    resp = await mcp_app.post(
        "/revoke",
        # The SDK's revocation form requires the client_secret key (empty for public clients).
        data={"client_id": client_id, "client_secret": "", "token": tokens["refresh_token"]},
    )
    assert resp.status_code == 200
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS,
            headers={**RPC_HEADERS, **bearer(tokens["access_token"])})).status_code == 401


# ------------------------------------------------------- scopes and roles


async def test_scope_enforcement(mcp_app, make_user):
    user_id = await make_user()
    client_id = await new_client(mcp_app)
    read_only = await token_for(client_id, user_id, ["chats:read"])

    ok = await sdk_call(mcp_app, read_only, "whoami")
    assert "error" not in ok.structuredContent
    denied = await sdk_call(mcp_app, read_only, "get_status")  # needs config:read
    assert denied.structuredContent["error"]["code"] == "forbidden"
    assert "config:read" in denied.structuredContent["error"]["message"]

    with_config = await token_for(client_id, user_id, ["chats:read", "config:read"])
    status = await sdk_call(mcp_app, with_config, "get_status")
    assert status.structuredContent["health"] in ("healthy", "degraded")


async def test_token_without_chats_read_cannot_reach_the_endpoint(mcp_app, make_user):
    user_id = await make_user()
    token = await token_for(await new_client(mcp_app), user_id, ["memory"])
    resp = await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(token)})
    assert resp.status_code == 403
    assert "insufficient_scope" in resp.headers["www-authenticate"]


async def test_admin_tool_needs_admin_role_and_scope(mcp_app_admin, make_user):
    mcp_app = mcp_app_admin
    plain = await make_user("plain")
    admin = await make_user("boss", roles=("user", "admin"))
    client_id = await new_client(mcp_app)

    # A non-admin whose token somehow carries the admin scope still gets nothing.
    t_plain = await token_for(client_id, plain, ["chats:read", "admin"])
    who = await sdk_call(mcp_app, t_plain, "whoami")
    assert "admin" not in who.structuredContent["scopes"]
    denied = await sdk_call(mcp_app, t_plain, "test_admin_ping")
    assert denied.structuredContent["error"]["code"] == "forbidden"

    # Admin role without the admin scope: denied.
    t_noscope = await token_for(client_id, admin, ["chats:read"])
    assert (await sdk_call(mcp_app, t_noscope, "test_admin_ping")).structuredContent["error"]["code"] == "forbidden"

    # Admin role and admin scope: allowed.
    t_admin = await token_for(client_id, admin, ["chats:read", "admin"])
    assert (await sdk_call(mcp_app, t_admin, "test_admin_ping")).structuredContent == {"pong": True}

    # Demoted since the token was issued: the role is re-checked on every call.
    from sqlalchemy import text

    async with store.session() as s:
        await s.execute(text("DELETE FROM user_roles WHERE user_id = :u AND role = 'admin'"), {"u": admin})
    assert (await sdk_call(mcp_app, t_admin, "test_admin_ping")).structuredContent["error"]["code"] == "forbidden"


async def test_admin_tools_are_not_listed_when_disabled(mcp_app, make_user):
    user_id = await make_user("boss2", roles=("user", "admin"))
    token = await token_for(await new_client(mcp_app), user_id, ["chats:read", "admin"])
    resp = await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(token)})
    names = resp.text
    assert "whoami" in names and "test_admin_ping" not in names


async def test_consent_refuses_admin_scope_for_non_admins(mcp_app_admin, make_user):
    mcp_app = mcp_app_admin
    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    _, challenge = pkce_pair()
    pid = pending_id_from(await authorize_to_pending(mcp_app, reg["client_id"], challenge, scope="chats:read admin"))
    resp = await mcp_app.post(
        f"/api/oauth/pending/{pid}/approve",
        json={"scopes": ["chats:read", "admin"]},
        headers=bearer(web_jwt(user_id)),
    )
    assert resp.status_code == 400


async def test_deactivated_user_loses_access_at_once(mcp_app, make_user):
    from sqlalchemy import text

    user_id = await make_user()
    token = await token_for(await new_client(mcp_app), user_id, ["chats:read"])
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(token)})).status_code == 200
    async with store.session() as s:
        await s.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": user_id})
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**RPC_HEADERS, **bearer(token)})).status_code == 401


async def test_host_and_origin_checks_on_mcp(mcp_app, make_user):
    user_id = await make_user()
    token = await token_for(await new_client(mcp_app), user_id, ["chats:read"])
    good = {**RPC_HEADERS, **bearer(token)}
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers=good)).status_code == 200
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**good, "Origin": "https://evil.example"})).status_code == 403
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**good, "Host": "evil.example"})).status_code == 421
    assert (await mcp_app.post("/mcp", json=LIST_TOOLS, headers={**good, "Origin": "https://claude.ai"})).status_code == 200


# --------------------------------------------------------------------- audit


async def test_every_call_is_audited_with_redacted_arguments(mcp_app, make_user, db):
    from sqlalchemy import text

    user_id = await make_user()
    client_id = await new_client(mcp_app)
    token = await token_for(client_id, user_id, ["chats:read"])
    await sdk_call(mcp_app, token, "list_chats", {"limit": 5})
    await sdk_call(mcp_app, token, "get_chat_history", {"chat_id": "secret-chat-id-" + "x" * 300})
    await sdk_call(mcp_app, token, "get_status")  # denied: no config:read
    async with db.get_session() as s:
        rows = (
            await s.execute(
                text("SELECT tool, scope, ok, error, args_redacted, user_id, client_id, duration_ms "
                     "FROM mcp_audit ORDER BY id")
            )
        ).all()
    assert [r[0] for r in rows] == ["list_chats", "get_chat_history", "get_status"]
    assert [r[2] for r in rows] == [True, False, False]
    assert rows[0][4]["limit"] == 5
    assert rows[0][5] == user_id and rows[0][6] == client_id and rows[0][7] is not None
    assert "...(+" in rows[1][4]["chat_id"] and len(rows[1][4]["chat_id"]) < 260
    assert rows[1][3].startswith("not_found")
    assert rows[2][3].startswith("forbidden")


def test_redaction_masks_secrets_and_stores_text_as_length():
    from servers.chat.mcp.audit import redact_args

    out = redact_args(
        {
            "text": "x" * 500,
            "api_key": "sk-123",
            "headers": {"Authorization": "Bearer abc", "ok": "fine"},
            "n": 3,
            "ids": list(range(30)),
        }
    )
    assert out["text"] == "[500 chars]"  # body-like arguments: length only
    assert out["api_key"] == "[redacted]"
    assert out["headers"] == {"Authorization": "[redacted]", "ok": "[redacted]"}
    assert out["n"] == 3 and len(out["ids"]) == 21


async def test_can_teach_store_and_patch_endpoint(mcp_app, make_user, published_resource_events):
    alice = await make_user("alice3")
    bob = await make_user("bob3")
    client_id, _, _, _ = await full_grant(mcp_app, alice, name="Claude Code")
    url = f"/api/oauth/apps/{client_id}"
    jwt = bearer(web_jwt(alice))

    assert await store.get_can_teach(alice, client_id) is False

    published_resource_events.clear()
    resp = await mcp_app.patch(url, json={"can_teach": True}, headers=jwt)
    assert resp.status_code == 200, resp.text
    assert resp.json()["client_id"] == client_id and resp.json()["can_teach"] is True
    assert any(e.resource == "oauth_app" and e.action == "updated" and e.id == client_id
               and e.user_id == alice for e in published_resource_events)
    assert await store.get_can_teach(alice, client_id) is True
    assert await store.get_can_teach(bob, client_id) is False
    apps = (await mcp_app.get("/api/oauth/apps", headers=jwt)).json()["apps"]
    assert apps[0]["can_teach"] is True

    assert (await mcp_app.patch(url, json={"can_teach": False}, headers=jwt)).json()["can_teach"] is False
    assert await store.get_can_teach(alice, client_id) is False

    # unknown client, another user's client, and a bad body
    assert (await mcp_app.patch("/api/oauth/apps/nope", json={"can_teach": True}, headers=jwt)).status_code == 404
    assert (await mcp_app.patch(url, json={"can_teach": True}, headers=bearer(web_jwt(bob)))).status_code == 404
    assert await store.get_can_teach(bob, client_id) is False
    assert (await mcp_app.patch(url, json={}, headers=jwt)).status_code == 422

    # revoking the app clears the trust row
    await mcp_app.patch(url, json={"can_teach": True}, headers=jwt)
    await mcp_app.delete(url, headers=jwt)
    assert await store.get_can_teach(alice, client_id) is False


async def test_mcp_client_can_teach_resolution(mcp_app, make_user, monkeypatch):
    from sparky.mcp_trust import mcp_client_can_teach

    alice = await make_user("alice4")
    monkeypatch.delenv("SPARKY_TRUSTED_MCP_CLIENTS", raising=False)
    assert await mcp_client_can_teach(alice, "c1") is False
    await store.set_can_teach(alice, "c1", True)
    assert await mcp_client_can_teach(alice, "c1") is True
    assert await mcp_client_can_teach("someone-else", "c1") is False
    assert await mcp_client_can_teach(alice, None) is False
    monkeypatch.setenv("SPARKY_TRUSTED_MCP_CLIENTS", "c2")  # the env still works
    assert await mcp_client_can_teach("someone-else", "c2") is True

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "get_can_teach", boom)
    assert await mcp_client_can_teach(alice, "c1") is False  # fails closed
    await store.set_can_teach(alice, "c1", False)
