"""Helpers shared by the MCP OAuth tests (plain module, importable as ``mcp_helpers``)."""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BASE = "http://localhost:8001"
REDIRECT = "http://localhost:53682/callback"


def web_jwt(user_id: str, roles=("user",)) -> str:
    """A web-UI JWT for the user, minted by the app's own auth code."""
    from services.auth_service import create_access_token

    return create_access_token(
        {"sub": user_id, "username": "x", "email": "x@example.test", "roles": list(roles)}
    )


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def register(client, *, redirect=REDIRECT, name="Test App", scope=None, auth="none"):
    body = {
        "redirect_uris": [redirect],
        "client_name": name,
        "token_endpoint_auth_method": auth,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    if scope:
        body["scope"] = scope
    resp = await client.post("/register", json=body)
    return resp


async def authorize_to_pending(client, client_id, challenge, *, scope=None, resource=None, redirect=REDIRECT, state="st4te"):
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if scope:
        params["scope"] = scope
    if resource:
        params["resource"] = resource
    resp = await client.get("/authorize", params=params)
    return resp


def pending_id_from(resp) -> str:
    assert resp.status_code == 302, resp.text
    location = resp.headers["location"]
    assert location.startswith("http://localhost:3000/oauth/consent?req="), location
    return parse_qs(urlparse(location).query)["req"][0]


async def full_grant(client, user_id, *, roles=("user",), scope=None, approve_scopes=None, redirect=REDIRECT, name="Test App"):
    """DCR -> authorize -> approve -> token. Returns (client_id, tokens, verifier, code)."""
    reg = (await register(client, redirect=redirect, name=name, scope=scope)).json()
    client_id = reg["client_id"]
    verifier, challenge = pkce_pair()
    resp = await authorize_to_pending(client, client_id, challenge, scope=scope, redirect=redirect)
    pending_id = pending_id_from(resp)
    jwt = web_jwt(user_id, roles)
    info = (await client.get(f"/api/oauth/pending/{pending_id}", headers=bearer(jwt))).json()
    scopes = approve_scopes or [s["name"] for s in info["scopes"] if s["default"]]
    approved = await client.post(
        f"/api/oauth/pending/{pending_id}/approve",
        json={"scopes": scopes},
        headers=bearer(jwt),
    )
    assert approved.status_code == 200, approved.text
    query = parse_qs(urlparse(approved.json()["redirect_url"]).query)
    assert query["state"] == ["st4te"]
    code = query["code"][0]
    token_resp = await client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect,
        },
    )
    return client_id, token_resp, verifier, code


async def sdk_call(app_client, access_token, tool, args=None):
    """Call a tool with the official SDK client (streamable HTTP, in-process)."""
    http = httpx.AsyncClient(
        transport=app_client._transport,
        base_url=BASE,
        headers=bearer(access_token),
    )
    async with http:
        async with streamable_http_client(f"{BASE}/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(tool, args or {})


async def issue_token(app_client, user_id, scopes=("chats:read",), *, name="Test App"):
    """An access token for the user with the given scopes (bypasses the consent flow)."""
    from servers.chat.mcp import store

    # One registered client per app (registration is rate limited per IP).
    cache = app_client.__dict__.setdefault("_test_client_ids", {})
    if name not in cache:
        cache[name] = (await register(app_client, name=name)).json()["client_id"]
    client_id = cache[name]
    issued = await store.issue_tokens(
        client_id=client_id,
        user_id=user_id,
        scopes=list(scopes),
        resource=f"{BASE}/mcp",
    )
    return issued.access_token


async def sdk_tool_names(app_client, access_token) -> set[str]:
    http = httpx.AsyncClient(
        transport=app_client._transport, base_url=BASE, headers=bearer(access_token)
    )
    async with http:
        async with streamable_http_client(f"{BASE}/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return {t.name for t in (await session.list_tools()).tools}
