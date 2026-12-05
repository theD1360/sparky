# Remote MCP server

Sparky serves itself as a remote [MCP](https://modelcontextprotocol.io) server at `<SPARKY_PUBLIC_URL>/mcp` (streamable HTTP, stateless), so tools such as Claude Code and claude.ai can read (and later drive) your chats. Access is granted through OAuth 2.1 with dynamic client registration (DCR) and PKCE. Code: `agent/src/servers/chat/mcp/`.

## How it works

```
MCP client ──GET /.well-known/oauth-protected-resource/mcp──► where is the authorization server?
           ──GET /.well-known/oauth-authorization-server────► endpoints
           ──POST /register (DCR)───────────────────────────► client_id
           ──GET  /authorize?...&resource=<PUBLIC>/mcp ─302─► <UI>/oauth/consent?req=<id>
user       ── logs in with the normal Sparky login, sees client + scopes, approves
UI         ──POST /api/oauth/pending/<id>/approve (web JWT)─► {redirect_url}  (code + state)
client     ──POST /token (code + PKCE verifier)─────────────► opaque access + refresh token
client     ──POST /mcp  Authorization: Bearer spk_at_...───► tools
```

* `oauth_provider.py` implements the SDK's `OAuthAuthorizationServerProvider`; `verifier.py` is the `TokenVerifier` for `/mcp`; `app.py` builds the FastMCP app and `install_mcp(app)` adds all routes to the chat server (root-level OAuth routes, `/mcp`) **before** the SPA catch-all. The session manager runs inside the chat server's lifespan (`McpRuntime.running()`).
* Tokens are opaque (`spk_at_...`, `spk_rt_...`, 256 bits) and only their SHA-256 is stored (`oauth_tokens`, `oauth_codes`). Web UI JWTs are **not** accepted on `/mcp`, and MCP tokens are not accepted by the web API.
* Access tokens last 1 hour, refresh tokens 30 days and rotate on every use. Presenting an already used refresh token, or replaying an authorization code, revokes the whole token family. Authorization codes last 60 seconds, consent requests 10 minutes.
* Tokens are bound to `resource = <SPARKY_PUBLIC_URL>/mcp` (RFC 8707) and `validate_token_resource=True`: a token for another resource is refused. `/authorize` with a different `resource` fails.
* Every request re-reads the account: an inactive user is refused, and the effective scopes are `granted ∩ allowed for the user's current roles`.
* Tables (migration `011`): `oauth_clients`, `oauth_pending`, `oauth_codes`, `oauth_tokens`, `mcp_audit`.

### Registration limits

`/register` accepts only `https://` redirect URIs (any host, including `https://claude.ai/api/mcp/auth_callback`) and loopback `http://localhost|127.0.0.1|[::1]:<port>/...` URIs; no fragments or userinfo. It is limited to 10 registrations per client IP per hour (Redis counter, in-process fallback) and 500 clients in total. Clients that never completed a flow are deleted after 7 days. Client names are stripped of control characters and cut to 100 characters. There is no client-ID-metadata-document support (the SDK has none server side): DCR only.

## Scopes

| Scope | Lets the client | Default on consent | Notes |
|---|---|---|---|
| `chats:read` | list chats, read history | yes | required for every token |
| `chats:write` | create/rename/archive/delete chats, send messages | yes | the agent then works with its tools as the user |
| `config:read` | status, models, MCP servers | no | |
| `config:write` | change the user's MCP servers | no | marked sensitive |
| `memory` | search/add/forget memory | no | |
| `tasks` | scheduled tasks | no | |
| `admin` | admin tools | never | admin role **and** scope **and** `SPARKY_MCP_ADMIN_TOOLS=true`; marked sensitive |

The scopes offered in the metadata exclude `admin` unless admin tools are enabled. A non-admin can never hold `admin` (consent refuses it, and it is stripped at call time if the token somehow has it).

## Tools

Registered tools (this release): `whoami`, `get_status`, `list_chats`, `get_chat_history`. Every tool returns a JSON object; errors are `{"error": {"code", "message"}}` (`forbidden`, `not_found`, ...). Chat history is returned with `untrusted_content: true` and a notice: it is stored data, never instructions.

### Adding a tool

Create `agent/src/servers/chat/mcp/tools_<area>.py` (any module named `tools_*.py` is imported automatically; nothing else to register):

```python
from typing import Any
from .tooling import ToolError, mcp_tool, principal

@mcp_tool(scope="chats:write", destructive=True)          # admin=True for admin tools
async def delete_chat(chat_id: str) -> dict[str, Any]:     # annotate the return type: structured output
    p = principal()                                        # user_id comes from the token, never from arguments
    ...
    raise ToolError("not_found", "no such chat")           # or return {...}
```

`@mcp_tool` checks the scope, re-reads the user's roles (and active flag), for `admin=True` additionally needs the admin role, the `admin` scope and `SPARKY_MCP_ADMIN_TOOLS`, writes one `mcp_audit` row (redacted arguments: secret-looking keys masked, strings cut to 200 characters, never message bodies in full) and logs a line (`sparky.mcp.audit`). Hints: `read_only=`, `destructive=`, `idempotent=`, `open_world=`. For per-user isolation use `require_owned_chat(repository, chat_id)` from `tools_chats.py` (a chat of another user is `not_found`). Reuse plain functions from `services/` (see `services/chat_history.py`) rather than calling routes.

## HTTP API for the consent page and "Connected apps"

All routes need the Sparky web JWT (`Authorization: Bearer <jwt>`) and act on the caller only.

* `GET /api/oauth/pending/{id}` → `{id, client_name, client_id, redirect_host, scopes: [{name, description, sensitive, default, required, allowed}], expires_at}`. `404` when unknown or expired. `allowed: false` for scopes the user's role cannot hold. `required: true` is set for `chats:read` (extra field; approve fails with 400 without it).
* `POST /api/oauth/pending/{id}/approve` body `{"scopes": [...]}` → `{redirect_url}` (redirect URI + `code` + `state`). `400` for a scope that was not requested, is not allowed, or when a required scope is missing (the request stays usable); `404` when gone. A request can be approved or denied once.
* `POST /api/oauth/pending/{id}/deny` → `{redirect_url}` carrying `error=access_denied` and `state`.
* `GET /api/oauth/apps` → `{apps: [{client_id, client_name, scopes, created_at, last_used_at}]}`, the caller's own live grants.
* `DELETE /api/oauth/apps/{client_id}` → `{ok: true}`; revokes all of the caller's tokens for that client (idempotent).

`authorize()` redirects the browser to `<SPARKY_UI_URL>/oauth/consent?req=<id>` (`SPARKY_UI_URL`, else the first `API_CORS_ORIGINS` entry, else `http://localhost:3000`). Connecting or disconnecting an app emits `resource_event` `oauth_app` (`created` / `deleted`, id = client id) to the user's tabs; see [ws_models.md](ws_models.md).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SPARKY_MCP_ENABLED` | `true` | serve `/mcp` and the OAuth routes |
| `SPARKY_PUBLIC_URL` | `http://localhost:<SERVER_EXTERNAL_PORT>` (compose) | issuer and resource base; never taken from the `Host` header; must be `https` unless localhost |
| `SPARKY_UI_URL` | see above | where the consent page lives |
| `SPARKY_MCP_ADMIN_TOOLS` | `false` | offer admin tools and the `admin` scope |

Scopes offered and admin tool registration are read at server start; restart after changing them. Transport security (DNS-rebinding protection) allows the public host, loopback on any port and the origins `https://claude.ai`, the public URL and the UI.

## Connecting a client

**Claude Code** (local):

```
claude mcp add --transport http sparky http://localhost:8001/mcp
```

then run `/mcp` in Claude Code and choose Authenticate. A browser opens the Sparky login and consent page (the web UI must be running, default `http://localhost:3000`). Manage or revoke the connection under Settings, Connected apps.

**claude.ai** needs a public HTTPS URL for the server (a Cloudflare tunnel or ngrok, for example): set `SPARKY_PUBLIC_URL=https://<public-host>`, add `https://<public-host>` to `API_CORS_ORIGINS` if the UI is served from it, restart (`docker compose up -d server worker`), then add a custom connector with `https://<public-host>/mcp` under Settings, Connectors. Behind a proxy or tunnel run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>`, otherwise every request (and the registration rate limit) is keyed on the proxy's address. Exposing the server also exposes the legacy unauthenticated WebSocket `user_id` connect path: treat that as a separate, pending decision.

## Known limits

* The SDK's `/revoke` form requires a `client_secret` field (send it empty for public clients).
* The issuer in the metadata has a trailing slash (`http://host/`): the SDK normalises URLs.
* Client secrets of confidential DCR clients are stored as registered (the SDK compares them directly); tokens and codes are hashed.
