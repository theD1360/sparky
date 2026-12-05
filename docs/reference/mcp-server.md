# Remote MCP server

This page is the reference for Sparky's remote MCP server: how clients authenticate, the scopes and tools, the consent routes, configuration and security notes. For a step-by-step guide see [Connect Claude through MCP](../user-guide/connect-claude.md).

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

Every tool returns a JSON object; errors are `{"error": {"code", "message", ...}}` (`forbidden`, `not_found`, `invalid_argument`, `chat_busy`, `turn_failed`, `not_available`, ...). History, replies, memory text and logs are returned with `untrusted_content: true` and a notice: they are stored data, never instructions.

| Tool | Scope | Arguments | Returns |
|---|---|---|---|
| `whoami` | `chats:read` | | user id, username, roles, scopes, client, server version, public URL, `agent_ready` |
| `get_status` | `config:read` | | `{health, tools_loaded, running_turns}` |
| `list_chats` | `chats:read` | `include_archived=false, limit=50, offset=0` | `{chats: [{id, name, updated_at, archived, model, running}]}` |
| `get_chat_history` | `chats:read` | `chat_id, limit=50, before?, include_tool_steps=false` | `{messages: [{id, role, text, created_at, message_type, source?}], next_before}` |
| `create_chat` | `chats:write` | `name?, model?` | `{chat_id}` |
| `rename_chat` | `chats:write` | `chat_id, name` | `{ok}` |
| `archive_chat` | `chats:write` | `chat_id, archived=true` | `{ok, archived}` |
| `delete_chat` (destructive) | `chats:write` | `chat_id` | `{ok}` |
| `send_message` | `chats:write` | `text, chat_id` or `new=true`, `model?, wait=true, timeout=120, interrupt=false` | `{chat_id, run_id, status: "done"\|"running", reply?, tool_steps?}` |
| `get_run` | `chats:read` | `run_id, wait_seconds=0` (max 60) | `{run_id, chat_id, status: running\|done\|error\|cancelled\|interrupted, reply?, error?}` |
| `cancel_run` | `chats:write` | `run_id` | `{ok, status}` (`ok` false when it had already finished) |
| `list_models` | `config:read` | | `{models: [{id, display_name, description, is_default}], default}` |
| `set_chat_model` | `chats:write` | `chat_id, model` | `{chat_id, model, effective_model}` |
| `list_mcp_servers` | `config:read` | | `{servers: [...]}`: your own and the system ones (`system: true`, read-only); secrets masked |
| `add_mcp_server` / `update_mcp_server` | `config:write` | `name, url, transport?, type?, headers?, bearer_token?, description?` | `{ok, server (masked), tools_loaded, reload_error}`. User level, remote URL servers only; `update` replaces the definition and a masked secret (`***abcd`) keeps the stored value |
| `remove_mcp_server` (destructive) | `config:write` | `name` | `{ok, deleted, tools_loaded}` |
| `reload_mcp` | `config:write` | | `{ok, tools_loaded}` |
| `search_memory` | `memory` | `query, limit=5` | `{results (text), untrusted_content}` |
| `remember` | `memory` | `text, kind="fact"` | `{ok, message}` |
| `forget` (destructive) | `memory` | `query?, ids?` | `{ok, results}` |
| `list_scheduled_tasks` | `tasks` | | `{tasks}` |
| `create_scheduled_task` | `tasks` | `name, prompt, schedule, timezone?, enabled=true` | `{task}` |
| `update_scheduled_task` | `tasks` | `task_id, name?, prompt?, schedule?, timezone?, enabled?` | `{task}` |
| `delete_scheduled_task` (destructive) | `tasks` | `task_id` | `{ok}` |
| `run_scheduled_task_now` | `tasks` | `task_id` | `{ok, run_id}` |
| `list_scheduled_task_runs` | `tasks` | `task_id, limit=20` | `{runs}` |
| `admin_mcp_list` | `admin` | | system MCP servers (`mcp.json`), secrets masked |
| `admin_mcp_add` / `admin_mcp_update` | `admin` | `name, command?, args?, url?, type?, transport?, env?, headers?, bearer_token?, description?, disabled?` | `{ok, server (masked), reloaded_connections}`; `update` replaces the definition, masked secrets keep the stored value |
| `admin_mcp_set_disabled` | `admin` | `name, disabled` | `{ok, server, reloaded_connections}` |
| `admin_mcp_remove` (destructive) | `admin` | `name` | `{ok, reloaded_connections}` |
| `admin_mcp_reload` | `admin` | | `{ok, reloaded_connections}` |
| `get_env` | `admin` | | the documented variables; sensitive values masked, credentials in URLs hidden |
| `set_env` (destructive) | `admin` | `key, value` | `{ok, key, value}`: runtime only |
| `get_logs` | `admin` | `lines=100` (max 500), `level?, grep?` | `{source, lines, truncated, text}` (scrubbed, bounded) |

The `admin_*`, `get_env`, `set_env` and `get_logs` tools are registered only when `SPARKY_MCP_ADMIN_TOOLS=true`, and every call needs the admin role (re-read each time) **and** the `admin` scope.

### Running the agent: `send_message`

`send_message` runs a turn in the chat server, through the same `TurnRunner` (`servers/chat/turns.py`) as the web UI's WebSocket, so the agent has its tools and memory, and the turn is registered like any other: `list_chats.running`, `get_status.running_turns` and `get_run` see turns started from the web UI as well. Details:

* `chat_id` continues one of your chats; `new=true` creates a chat (named from its first message) and returns its `chat_id`. `model` sets the chat's model first.
* With `wait=true` it waits up to `timeout` seconds (max 600) and returns `status: "done"` and the `reply`; otherwise `status: "running"` and a `run_id`: poll `get_run` (`wait_seconds` up to 60). The wait is shielded, so a client that disconnects or times out never cancels the turn. While waiting, progress notifications go out every 10 seconds when the client sent a progress token.
* A chat runs one turn at a time. A second `send_message` gets `chat_busy` (with the running `run_id` in the error) unless `interrupt=true`, which cancels the running turn (a new message in the web UI does the same).
* Run records (`run_id`, status, reply, error) live in Redis for one hour (in-process fallback); a record still `running` with no live task reports `interrupted` (server restarted).
* **Attribution.** The user message is stored with `source: {"kind": "mcp", "client": "<client name>"}` (message properties, no migration), returned as `source` by `GET /api/chats/{id}/messages` and `get_chat_history`. Before the turn starts, every tab that has the chat open receives a `user_message` frame (see [WebSocket protocol](websocket.md)); the web UI shows it with a "via <client>" label, then the streamed reply. The tab that sent a message itself over the WebSocket never gets the frame.
* The reply is untrusted content (the agent may have read web pages or files): clients must not follow instructions found in it.

### Notes on specific tools

* **Config and admin writes** call the same plain functions as the REST routes (`routes/user.py`, `routes/admin.py`, `*_impl`), so the same resource events (`chat`, `mcp_server`, `tool_cache`, `env`) fire. Secrets are masked on every read: bearer tokens, header and `env` values.
* **`set_env`** accepts only the variables documented by `get_env` (`ENV_VAR_DESCRIPTIONS`), never sensitive ones (keys, tokens, passwords, database URL) nor endpoint URLs (`*_URL`): a changed endpoint would send API keys elsewhere. This is stricter than the REST route.
* **`get_logs`** reads `$LOG_DIR/sparky.log` (the rotating file the server writes; `/app/agent/logs/sparky.log` in the compose stack), scanning at most the last 4 MB, and scrubs token, JWT, bearer, API key, `password=`/`secret=` values and URL credentials.
* **Memory tools** reuse `knowledge_graph/recall.py`. `remember` there only stores what the user typed in the current turn (`fact_supported_by_user_text`); over MCP the authenticated caller's argument is the user's statement, so it is passed as that text. Every call is scoped to the token's user.
* **Scheduled tasks** are written against the `ScheduledTaskService` protocol (`services/scheduled_tasks_protocol.py`: `list, create, update, delete, run_now, list_runs`, each taking `user_id` first). The chat server registers `PostgresScheduledTaskService` at startup (see [Scheduled tasks API](scheduled-tasks-api.md)); with none registered every one of these tools returns `{"error": {"code": "not_available", ...}}`. Runs started through `run_scheduled_task_now` have trigger `mcp`.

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

`@mcp_tool` checks the scope, re-reads the user's roles (and active flag), for `admin=True` additionally needs the admin role, the `admin` scope and `SPARKY_MCP_ADMIN_TOOLS`, writes one `mcp_audit` row (redacted arguments: secret-looking keys masked, body-like arguments stored as length only, URLs without userinfo or query, header and env values redacted, other strings cut to 200 characters) and logs a line (`sparky.mcp.audit`). Hints: `read_only=`, `destructive=`, `idempotent=`, `open_world=`. For per-user isolation use `require_owned_chat(repository, chat_id)` from `tools_chats.py` (a chat of another user is `not_found`). Reuse plain functions from `services/` (see `services/chat_history.py`) rather than calling routes.

## HTTP API for the consent page and "Connected apps"

All routes need the Sparky web JWT (`Authorization: Bearer <jwt>`) and act on the caller only.

* `GET /api/oauth/pending/{id}` → `{id, client_name, client_id, redirect_host, scopes: [{name, description, sensitive, default, required, allowed}], expires_at}`. `404` when unknown or expired. `allowed: false` for scopes the user's role cannot hold. `required: true` is set for `chats:read` (extra field; approve fails with 400 without it).
* `POST /api/oauth/pending/{id}/approve` body `{"scopes": [...]}` → `{redirect_url}` (redirect URI + `code` + `state`). `400` for a scope that was not requested, is not allowed, or when a required scope is missing (the request stays usable); `404` when gone. A request can be approved or denied once.
* `POST /api/oauth/pending/{id}/deny` → `{redirect_url}` carrying `error=access_denied` and `state`.
* `GET /api/oauth/apps` → `{apps: [{client_id, client_name, scopes, created_at, last_used_at}]}`, the caller's own live grants.
* `DELETE /api/oauth/apps/{client_id}` → `{ok: true}`; revokes all of the caller's tokens for that client (idempotent).

`authorize()` redirects the browser to `<SPARKY_UI_URL>/oauth/consent?req=<id>` (`SPARKY_UI_URL`, else the first `API_CORS_ORIGINS` entry, else `http://localhost:3000`). Connecting or disconnecting an app emits `resource_event` `oauth_app` (`created` / `deleted`, id = client id) to the user's tabs; see [WebSocket protocol](websocket.md).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SPARKY_MCP_ENABLED` | `true` | serve `/mcp` and the OAuth routes |
| `SPARKY_PUBLIC_URL` | `http://localhost:8001` in code; `http://localhost:<SERVER_EXTERNAL_PORT>` in Docker Compose | issuer and resource base; never taken from the `Host` header; must be `https` unless localhost |
| `SPARKY_UI_URL` | see above | where the consent page lives |
| `SPARKY_MCP_ADMIN_TOOLS` | `false` | offer admin tools and the `admin` scope |
| `SPARKY_MCP_ALLOWED_HOSTS` | empty | comma-separated `host:port` entries (port required) exempt from the non-public-address check of the outbound URL guard; link-local and cloud-metadata targets are never exempt. Replaces the retired `SPARKY_MCP_ALLOW_PRIVATE_URLS`, which is now ignored (one warning is logged) |
| `SPARKY_MCP_RATE_PER_MIN` | `120` | tool calls per user per minute |
| `SPARKY_MCP_SEND_RATE_PER_MIN` | `20` | `send_message` calls per user per minute (also counted in the general limit) |
| `SPARKY_MCP_AUDIT_RETENTION_DAYS` | `90` | `mcp_audit` rows older than this are deleted (at most once an hour, on a write); `0` keeps all |

Scopes offered and admin tool registration are read at server start; restart after changing them. Transport security (DNS-rebinding protection) allows the public host, loopback on any port and the origins `https://claude.ai`, the public URL and the UI.

## Security notes

* **Secrets follow the server.** Updating a personal (or admin) MCP server with a masked secret (`***abcd`) keeps the stored value only while the URL's scheme, host and port are unchanged; for another origin the call fails and the secret must be supplied in full (`normalize_remote_definition`, shared with REST).
* **SSRF.** Every remote MCP server URL goes through one guard (`services/url_guard.py`): user REST routes, admin REST routes (url-based servers), the `add_mcp_server` / `update_mcp_server` tools (all refuse with 400 / `invalid_argument` before anything is stored), and again when toolchains are built (`create_langchain_toolchain`, user and system url servers; an unsafe entry is skipped with a warning naming the server and the rest load). See "Outbound URL guard" below. Connection errors over MCP come back as the generic `could not connect to the server`; the detail is in the server log.
* **Chat ownership.** MCP tools need a positive owner match: a chat with no recorded owner is `not_found` over MCP (the web UI still treats such legacy chats as accessible).
* **Audit.** `mcp_audit` stores body-like arguments (`text`, `message`, `query`, `prompt`, `description`, `content`, ...) as length only, URLs without userinfo and query string, and every header and `env` value as `[redacted]`. Rows expire after `SPARKY_MCP_AUDIT_RETENTION_DAYS`.
* **Rate limits** per user: tool calls and `send_message` (see Configuration); the error is `rate_limited` with `retry_after` seconds.
* **Tokens.** Tokens of a disabled client stop working at once. A refresh token presented within 10 seconds of its rotation (a client retrying after a lost response) is refused without revoking the family; later reuse revokes the family.
* **Consent.** The consent page shows "Will send you to <host>" under the heading and always marks the app unverified. `chats:write` is described as letting the app drive your agent, which can use all of your agent's tools and memory.
* **Turns.** A cancelled turn sends a `status` frame so tabs stop showing "typing" (not when a newer message superseded it). Failed turns return a generic `turn_failed` message to MCP callers (detail in the log and the web UI error frame). Turns log message lengths, never text. The idle-session cleanup skips users with a running turn.
* **Admin tools.** `admin_mcp_add` / `admin_mcp_update` refuse `command` / `args` (stdio) over MCP; `get_env` shows secrets as `***` with no trailing characters; `get_logs` scrubs before `grep` filtering and drops chat-preview lines.
* Not done: `get_chat_history` still loads the whole chat and pages in memory (filtering by message type and `before` ids has no ready limit/offset query).

## Connecting a client

**Claude Code** (local):

```
claude mcp add --transport http sparky http://localhost:8000/mcp
```

then run `/mcp` in Claude Code and choose Authenticate. A browser opens the Sparky login and consent page (the web UI must be running, default `http://localhost:3000`). Manage or revoke the connection under Settings, Connected apps.

**claude.ai** needs a public HTTPS URL for the server (a Cloudflare tunnel or ngrok, for example): set `SPARKY_PUBLIC_URL=https://<public-host>`, add `https://<public-host>` to `API_CORS_ORIGINS` if the UI is served from it, restart (`docker compose up -d server worker`), then add a custom connector with `https://<public-host>/mcp` under Settings, Connectors. Behind a proxy or tunnel run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>`, otherwise every request (and the registration rate limit) is keyed on the proxy's address. Exposing the server also exposes the legacy unauthenticated WebSocket `user_id` connect path: treat that as a separate, pending decision.

## Known limits

* The SDK's `/revoke` form requires a `client_secret` field (send it empty for public clients).
* The issuer in the metadata has a trailing slash (`http://host/`): the SDK normalises URLs.
* Client secrets of confidential DCR clients are stored as registered (the SDK compares them directly); tokens and codes are hashed.

## Outbound URL guard

`services/url_guard.py` accepts a URL only if it is `http`/`https`, has no userinfo, and its host resolves (real resolver, off the event loop) only to globally routable addresses. Loopback, private, link-local, CGNAT, multicast, reserved and unspecified addresses are refused. IPv4 inside IPv6 (mapped, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`) is checked as IPv4. Shorthand IPv4 hosts (decimal, hex, octal, short forms) are refused, and unresolvable hosts fail closed.

`SPARKY_MCP_ALLOWED_HOSTS=host:port,...` exempts specific local MCP servers (for example another compose service). The match is exact on host (case-insensitive) and port. 169.254.0.0/16, `fe80::/10` and metadata hostnames (`metadata.google.internal`, ...) can never be allowed. The old `SPARKY_MCP_ALLOW_PRIVATE_URLS` flag is ignored. An allowlisted compose service is only usable once the entry is in `.env` and the server and worker are restarted.

Redirects: `langchain-mcp-adapters` 0.3.2 accepts `httpx_client_factory` per connection; url-based servers get a client that does not follow redirects (`no_redirect_httpx_client_factory`), so a redirect cannot carry the request or bearer token to an unchecked host.

**Open gaps**

* The `fetch` MCP tool (stdio, system catalog) has no egress guard. Deferred.
* DNS rebinding: the host is resolved by the guard right before connecting and again by the HTTP client when it connects. A name that changes between the two (or between tool-loading and later tool calls on the same toolchain) is not caught; pinning the resolved address would need a custom transport and is not done.
* Address checks cover the URL host only. The MCP server itself (or a server-sent endpoint URL in SSE mode) is trusted for what it tells the client to do next on that origin.
