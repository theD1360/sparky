# Connect Claude (or another client) through MCP

This page shows how to let Claude Code, claude.ai or any other MCP client use your Sparky: read your chats, send messages, and optionally use memory and scheduled tasks.

Sparky is also a remote [MCP](https://modelcontextprotocol.io) server at `/mcp`. A client signs in with OAuth. You approve it on a consent page, you choose what it may do, and you can revoke it at any time. The protocol details, every tool and every scope are in the [Remote MCP server reference](../reference/mcp-server.md).

## Connect Claude Code on the same machine

1. Make sure Sparky and the web UI are running. The server must be reachable at `http://localhost:8000` and the UI at `http://localhost:3000`.
2. Add the server to Claude Code:

    ```bash
    claude mcp add --transport http sparky http://localhost:8000/mcp
    ```

    **Settings, Connected apps** in Sparky shows this command with the right address.

3. In Claude Code run `/mcp`, choose **sparky** and select **Authenticate**.
4. A browser opens the Sparky login if you are signed out, then a consent page that reads "Claude Code wants to connect". It shows:
    - "Will send you to" and the host the approval returns to,
    - a note that the app registered itself and is unverified,
    - the permissions it asks for, under "Allow Claude Code to", with **Required** and **Sensitive** marks.
5. Review the permissions, then choose **Allow**. **Deny** refuses.

![The consent page with the requested permissions and Allow and Deny buttons](../assets/screenshots/oauth-consent.png)

## What a client may be allowed to do

| Permission | Lets the app |
|------------|--------------|
| `chats:read` | List chats and read their history. Always required. |
| `chats:write` | Create, rename, archive and delete chats, and send messages. A message runs your agent with all its tools and memory, as you. This is marked as sensitive. |
| `config:read` | See status, models and MCP servers. Off by default. |
| `config:write` | Change your personal MCP servers. Off by default, sensitive. |
| `memory` | Search, add and forget memory. Off by default. |
| `tasks` | Manage scheduled tasks. Off by default. |
| `admin` | Admin tools. Never offered unless `SPARKY_MCP_ADMIN_TOOLS=true`, and only for admins. |

Messages an app sends never ask for approvals in the web UI. A shell command, git change or sensitive edit in such a turn is rejected automatically, so a connected app cannot approve actions on your behalf. See [Approvals](approvals.md#when-nobody-can-approve).

## See what an app did

When an app sends a message into a chat you have open, you see it in that chat with the label "via <client name>", for example "via Claude Code", and then the streamed reply. Admins can read the audit rows (`mcp_audit`).

## Revoke an app

Open **Settings**, then **Connected apps**, then **Disconnect** next to the app. All its tokens are revoked at once.

## Connect claude.ai (needs a public HTTPS address)

claude.ai cannot reach `localhost`. Give the server a public HTTPS address with a tunnel or a reverse proxy, then:

1. Set `SPARKY_PUBLIC_URL=https://<public-host>` in `.env`. Add `https://<public-host>` to `API_CORS_ORIGINS` if the UI is served from it, and set `SPARKY_UI_URL` to the UI's address.
2. Apply the change, then add the connector in claude.ai, Settings, Connectors, with `https://<public-host>/mcp`.

    ```bash
    docker compose up -d server worker
    ```

3. Behind a proxy or tunnel, run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>`. Otherwise every request, and the registration rate limit, is keyed on the proxy's address.

!!! danger "Exposing the server exposes more than MCP"
    A public address reaches the whole API. In particular the WebSocket still accepts a connection that names a bare `user_id` without a token (a deprecated path used by the terminal client). Read [Production and hardening](../operations/hardening.md) before you expose Sparky.

See [Worked example 7](../examples/index.md#7-connect-claude-as-a-remote-mcp-client).
