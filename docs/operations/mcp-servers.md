# MCP servers and tool loading

This page explains how Sparky gets its tools: the system catalog in `agent/mcp.json`, personal servers, how tools are loaded and named, the outbound URL guard, and how to reload and troubleshoot.

Sparky's tools come from three places: the built-in file, shell and planning tools of Deep Agents, in-process memory and schedule tools, and [MCP](https://modelcontextprotocol.io) servers. This page is about the MCP servers. The full tool list is in [Agent capabilities and tools](../reference/capabilities.md).

## The system catalog: `agent/mcp.json`

`agent/mcp.json` lists the MCP servers every user gets. The file is not in git (it may hold keys). Without it only the `knowledge` server is loaded, because Sparky always adds that one. Start from the template:

```bash
cp agent/mcp.example.json agent/mcp.json
```

The template defines five servers.

| Server | How it runs | Gives the agent |
|--------|-------------|-----------------|
| `git` | `uvx mcp-server-git` on `SPARKY_WORKSPACE` | git status, diff, log, commit, branch and more. Changing tools need [approval](../user-guide/approvals.md). |
| `fetch` | `uvx mcp-server-fetch` | Read a URL as markdown. |
| `time` | `uvx mcp-server-time` | Current time and time zone conversion. |
| `duckduckgo` | `uvx ... ddg-search-mcp` | Web search. |
| `knowledge` | `python src/tools/knowledge/server.py` | Workflow tools and the slash-command prompts. |

The format is the same as Claude Desktop's `mcpServers`: a `command` and `args` for a local process, or a `url` for a remote server, optionally with `bearerToken`, `headers`, `env`, `description` and `disabled`. `${VAR}` and `${VAR:-default}` placeholders are filled from the environment. The Docker image installs `uv` and warms the template's packages so the first start is fast.

Administrators edit the catalog on the admin page, MCP servers tab (see [Accounts, roles and the admin page](../user-guide/accounts-and-admin.md#mcp-servers)), which writes `agent/mcp.json`. You can also edit the file and reload.

## Personal servers

Each user can add remote servers of their own in **Settings, Tools**. Personal servers are remote URLs only. They cannot start a local command, and they cannot reuse the name of a system server. Their tools are loaded only into that user's chats. Bearer tokens are stored masked in the UI; a stored secret never follows a changed URL to a different host. See [Settings](../user-guide/settings.md#tools).

## How tools load

- **Lazily.** When a user opens a chat for the first time, Sparky builds that user's toolchain: the system catalog plus their personal servers. The server itself starts without waiting for tools. Set `SPARKY_MCP_PRELOAD_AT_STARTUP=true` to load at startup instead.
- **Per user.** Each user has their own toolchain and MCP sessions. It is cleaned up when the user disconnects.
- **With limits.** Discovery of one server times out after `SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS` (120), and at most `SPARKY_MCP_SERVER_LOAD_CONCURRENCY` (2) servers start at once. A server that fails is retried after `SPARKY_MCP_LOAD_RETRY_TTL_SECONDS` (300). One failing server does not stop the rest.
- **Prompts and resources** (slash commands and `@` references) are listed in the background with their own timeout and concurrency (`SPARKY_MCP_CATALOG_TIMEOUT_SECONDS`, 5, and `SPARKY_MCP_CATALOG_CONCURRENCY`, 2).
- **Names.** With `SPARKY_MCP_TOOL_NAME_PREFIX=true` (the Compose default), tool names get their server name as a prefix, so `git_status` of the `git` server becomes `git_git_status`. This avoids clashes with the built-in `read_file`, `execute` and others. The code default when the variable is unset is off.
- **Allowlist.** `SPARKY_MCP_TOOL_ALLOWLIST` limits the agent to the tool names you list. Empty means all tools.

## Reload

After you change `agent/mcp.json` or a personal server:

- the admin page and **Settings, Tools** reload the tools when you save,
- the admin MCP servers tab has a reload action for one server,
- the API routes are `POST /api/admin/mcp/reload`, `POST /api/admin/servers/{name}/reload` and `POST /api/user/{user_id}/mcp/reload`.

## The outbound URL guard

Every remote MCP server URL, from a user, an admin or an MCP client, is checked before it is stored and again when tools load. A URL that points to a private or internal address is refused with "URL is not allowed: the host must be a publicly reachable http(s) address".

To use a server that really is local, for example another container, allow it by exact `host:port`:

```text
SPARKY_MCP_ALLOWED_HOSTS=my-mcp:8080,localhost:9000
```

Then apply it with `docker compose up -d server worker`. A plain `restart` does not pick up the change. The rules, the gaps and the reasons are in [Production and hardening](hardening.md#the-mcp-outbound-url-guard).

## Check what is loaded

On the admin page, **Cache management** shows whether the toolchain is initialized and the total server count. The API route is `GET /api/admin/tool_cache_status` (admin only). Ask Sparky in chat: "Which tools do you have right now?" The Help dialog lists commands and resources.

## Troubleshooting

| Symptom | What to check |
|---------|---------------|
| No search, fetch or git tools | `agent/mcp.json` does not exist. Copy the template and reload. |
| A server never loads | Look for its name in `docker compose logs server`. For `uvx` servers check network access. Raise `SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS` for slow first starts. |
| "URL is not allowed" | The host resolves to a private address. Use a public URL or add `host:port` to `SPARKY_MCP_ALLOWED_HOSTS`. |
| A new `.env` value has no effect | Use `docker compose up -d server worker`, not `restart`. |
| Tools missing for one user only | That user's personal servers. Check **Settings, Tools** and reload. |
