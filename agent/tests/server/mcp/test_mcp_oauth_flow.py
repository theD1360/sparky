"""Full OAuth flow against the in-process app, plus the SDK client calling tools."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from mcp_helpers import (
    BASE,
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

pytestmark = pytest.mark.integration


async def test_metadata_documents(mcp_app):
    prm = (await mcp_app.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert prm["resource"] == f"{BASE}/mcp"
    assert prm["authorization_servers"] == [f"{BASE}/"] or prm["authorization_servers"] == [BASE]
    asm = (await mcp_app.get("/.well-known/oauth-authorization-server")).json()
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["registration_endpoint"] == f"{BASE}/register"
    assert "admin" not in asm["scopes_supported"]  # admin tools are off by default


async def test_unauthenticated_mcp_is_401_with_resource_metadata(mcp_app):
    resp = await mcp_app.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert resp.status_code == 401
    assert "resource_metadata" in resp.headers["www-authenticate"]
    assert "/.well-known/oauth-protected-resource/mcp" in resp.headers["www-authenticate"]


async def test_full_flow_then_tool_call_with_sdk_client(mcp_app, make_user):
    user_id = await make_user("alice")
    client_id, token_resp, _, _ = await full_grant(mcp_app, user_id, name="Claude Code")
    assert token_resp.status_code == 200, token_resp.text
    tokens = token_resp.json()
    assert tokens["access_token"].startswith("spk_at_")
    assert tokens["refresh_token"].startswith("spk_rt_")
    assert set(tokens["scope"].split()) == {"chats:read", "chats:write"}

    result = await sdk_call(mcp_app, tokens["access_token"], "whoami")
    assert not result.isError
    body = result.structuredContent
    assert body["user_id"] == user_id
    assert body["username"] == "alice"
    assert body["client"]["client_name"] == "Claude Code"
    assert body["scopes"] == ["chats:read", "chats:write"]

    listed = await sdk_call(mcp_app, tokens["access_token"], "list_chats")
    assert listed.structuredContent == {"chats": []}


async def test_tokens_are_stored_hashed(mcp_app, make_user, db):
    from sqlalchemy import text

    user_id = await make_user()
    _, token_resp, _, code = await full_grant(mcp_app, user_id)
    tokens = token_resp.json()
    async with db.get_session() as s:
        rows = (await s.execute(text("SELECT access_hash, refresh_hash FROM oauth_tokens"))).all()
        codes = (await s.execute(text("SELECT code_hash FROM oauth_codes"))).all()
    flat = {h for row in rows for h in row} | {c[0] for c in codes}
    for secret in (tokens["access_token"], tokens["refresh_token"], code):
        assert secret not in flat
    assert len(rows) == 1 and len(rows[0][0]) == 64


async def test_wrong_code_verifier_is_rejected(mcp_app, make_user):
    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    verifier, challenge = pkce_pair()
    pending_id = pending_id_from(await authorize_to_pending(mcp_app, reg["client_id"], challenge))
    jwt = web_jwt(user_id)
    approved = await mcp_app.post(
        f"/api/oauth/pending/{pending_id}/approve",
        json={"scopes": ["chats:read"]},
        headers=bearer(jwt),
    )
    code = parse_qs(urlparse(approved.json()["redirect_url"]).query)["code"][0]
    bad = await mcp_app.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": reg["client_id"],
            "code": code,
            "code_verifier": "x" * 64,
            "redirect_uri": REDIRECT,
        },
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_grant"
    # The right verifier still works afterwards (the code was not consumed).
    ok = await mcp_app.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": reg["client_id"],
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        },
    )
    assert ok.status_code == 200


async def test_code_replay_fails_and_revokes_the_tokens_it_made(mcp_app, make_user):
    user_id = await make_user()
    client_id, first, verifier, code = await full_grant(mcp_app, user_id)
    assert first.status_code == 200
    access = first.json()["access_token"]
    replay = await mcp_app.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        },
    )
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
    # The tokens issued from the first exchange are now dead.
    result = await mcp_app.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**bearer(access), "Accept": "application/json, text/event-stream"},
    )
    assert result.status_code == 401


async def _refresh(client, client_id, refresh_token):
    return await client.post(
        "/token",
        data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh_token},
    )


async def _age_rotations(db):
    from sqlalchemy import text

    async with db.get_session() as s:
        await s.execute(text("UPDATE oauth_tokens SET rotated_at = rotated_at - interval '1 minute'"))


async def test_refresh_rotation_and_reuse_revokes_the_family(mcp_app, make_user, db):
    user_id = await make_user()
    client_id, first, _, _ = await full_grant(mcp_app, user_id)
    t1 = first.json()

    second = await _refresh(mcp_app, client_id, t1["refresh_token"])
    assert second.status_code == 200, second.text
    t2 = second.json()
    assert t2["refresh_token"] != t1["refresh_token"]
    assert t2["access_token"] != t1["access_token"]

    headers = {"Accept": "application/json, text/event-stream"}
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    # The new access token works, the rotated one does not.
    assert (await mcp_app.post("/mcp", json=rpc, headers={**headers, **bearer(t2["access_token"])})).status_code == 200
    assert (await mcp_app.post("/mcp", json=rpc, headers={**headers, **bearer(t1["access_token"])})).status_code == 401

    # Replaying the spent refresh token (after the grace window) is refused and kills
    # the whole family.
    await _age_rotations(db)
    reuse = await _refresh(mcp_app, client_id, t1["refresh_token"])
    assert reuse.status_code == 400 and reuse.json()["error"] == "invalid_grant"
    assert (await mcp_app.post("/mcp", json=rpc, headers={**headers, **bearer(t2["access_token"])})).status_code == 401
    assert (await _refresh(mcp_app, client_id, t2["refresh_token"])).status_code == 400


async def test_just_rotated_refresh_token_is_refused_without_revoking_the_family(mcp_app, make_user, db):
    user_id = await make_user()
    client_id, first, _, _ = await full_grant(mcp_app, user_id)
    t1 = first.json()
    t2 = (await _refresh(mcp_app, client_id, t1["refresh_token"])).json()

    # A client retrying within the grace window gets an error, but nothing is revoked.
    retry = await _refresh(mcp_app, client_id, t1["refresh_token"])
    assert retry.status_code == 400 and retry.json()["error"] == "invalid_grant"
    t3 = await _refresh(mcp_app, client_id, t2["refresh_token"])
    assert t3.status_code == 200, t3.text

    # Later the same replay is treated as theft.
    await _age_rotations(db)
    assert (await _refresh(mcp_app, client_id, t1["refresh_token"])).status_code == 400
    assert (await _refresh(mcp_app, client_id, t3.json()["refresh_token"])).status_code == 400


async def test_authorize_with_wrong_resource_is_refused(mcp_app):
    reg = (await register(mcp_app)).json()
    _, challenge = pkce_pair()
    resp = await authorize_to_pending(
        mcp_app, reg["client_id"], challenge, resource="https://evil.example/mcp"
    )
    assert resp.status_code == 302
    assert resp.headers["location"].startswith(REDIRECT)
    assert parse_qs(urlparse(resp.headers["location"]).query)["error"] == ["invalid_request"]


async def test_token_bound_to_another_resource_is_rejected_on_mcp(mcp_app, make_user):
    from servers.chat.mcp import store

    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    issued = await store.issue_tokens(
        client_id=reg["client_id"],
        user_id=user_id,
        scopes=["chats:read"],
        resource="https://other.example/mcp",
    )
    resp = await mcp_app.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream", **bearer(issued.access_token)},
    )
    assert resp.status_code == 401


async def test_web_ui_jwt_is_not_accepted_on_mcp(mcp_app, make_user):
    user_id = await make_user()
    resp = await mcp_app.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream", **bearer(web_jwt(user_id))},
    )
    assert resp.status_code == 401
    # ... and an MCP token is not accepted by the web API.
    _, token_resp, _, _ = await full_grant(mcp_app, user_id)
    api = await mcp_app.get(
        "/api/oauth/apps", headers=bearer(token_resp.json()["access_token"])
    )
    assert api.status_code == 401


async def test_deny_redirects_with_access_denied(mcp_app, make_user):
    user_id = await make_user()
    reg = (await register(mcp_app)).json()
    _, challenge = pkce_pair()
    pending_id = pending_id_from(await authorize_to_pending(mcp_app, reg["client_id"], challenge))
    resp = await mcp_app.post(
        f"/api/oauth/pending/{pending_id}/deny", headers=bearer(web_jwt(user_id))
    )
    query = parse_qs(urlparse(resp.json()["redirect_url"]).query)
    assert query["error"] == ["access_denied"] and query["state"] == ["st4te"]
    again = await mcp_app.get(f"/api/oauth/pending/{pending_id}", headers=bearer(web_jwt(user_id)))
    assert again.status_code == 404
