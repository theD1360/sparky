# Troubleshooting

This page lists common problems, grouped by where you notice them, with the check and the fix for each.

## Start-up

### `docker compose up` stops with "set OMNIROUTE_JWT_SECRET in .env"

Compose requires `OMNIROUTE_JWT_SECRET`, `OMNIROUTE_API_KEY_SECRET` and `OMNIROUTE_INITIAL_PASSWORD`, even if you never use OmniRoute. Generate them as shown in the [quick start](../getting-started/quick-start.md) and add them to `.env`.

### The page loads but sign-in, chats or the Brain show errors

The tables do not exist yet. Run the migrations:

```bash
docker compose exec server sparky db migrate
```

If the server logged database errors before you ran it, restart afterwards: `docker compose restart server worker`. Also check the health endpoint, whose `startup_error` field gives the reason when the server could not initialize:

```bash
curl http://localhost:8000/health
```

### "Column embedding does not exist" or a missing `kg_nodes` table

Same cause: run `sparky db migrate`.

### The UI cannot reach the API (network errors, CORS errors)

- `REACT_APP_API_URL` must be the address your browser uses for the API (`http://localhost:8000` by default).
- If you changed `SERVER_EXTERNAL_PORT`, change `REACT_APP_API_URL` to the same port.
- If you open the UI from another address, add that origin to `API_CORS_ORIGINS`.
- Apply changes with `docker compose up -d`, not `restart`.

### A port is already in use

Change the host side of the mapping. For the API set `SERVER_EXTERNAL_PORT` in `.env` and `REACT_APP_API_URL` to match. For PostgreSQL and Redis set `POSTGRES_EXTERNAL_PORT` and `REDIS_EXTERNAL_PORT`.

### Permission errors on `agent/logs`

```bash
sudo chown -R "$USER":"$USER" agent/logs
```

### The database was reset by accident

`docker compose down -v` deletes the data volumes. Restore from a backup, see [Database, migrations and backups](database.md). Without one the data is gone.

## Chat

### Sparky has no search, fetch or git tools

`agent/mcp.json` is missing. Run `cp agent/mcp.example.json agent/mcp.json`, then reload the tools from the admin page or restart `server`. See [MCP servers and tool loading](mcp-servers.md).

### "Server not ready" or "Tool initialization failed"

The first message is the server saying it has no usable resources: see `startup_error` in `/health`. The second means the toolchain failed to build; the server log names the failing MCP server. A server that hangs is stopped after `SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS`.

### The model call fails

- For `gemini-*` models, `GOOGLE_API_KEY` must be set and valid.
- For `openai:` models, `OPENAI_API_KEY` and `OPENAI_BASE_URL` must be set, and a provider must be connected in OmniRoute.
- Run `docker compose exec server sparky list-models` to see which models the server can reach.
- A turn that hits a call limit ends with a message that names the limit. See [Safety](../concepts/safety.md#call-limits).

### A turn stops with "The run was cancelled"

It was stopped, replaced by a newer message, timed out (30 minutes for chat, 3 hours for research), or the server shut down. The message gives the reason.

### An approval card never shows, or Sparky says "No approver available"

The turn had nobody to ask: a scheduled run, an MCP client, or the terminal chat. See [Approvals](../user-guide/approvals.md#when-nobody-can-approve).

## Memory and the Brain

### The Brain is empty

Learning is in the background. Check that the `worker` service is running (`docker compose ps`), then wait about a minute after your last message, or send three messages. In the worker log, look for compile lines. Also check that the chat does not have **Don't learn from this chat** on, and that `SPARKY_DB_URL` is a PostgreSQL URL.

### A compile fails

Common causes: the chat model of the compiler does not support tool calling, the embedding provider rejects the request, or the embedding size does not match the column. See [How Sparky remembers](../concepts/memory.md#failure-behaviour) for what each failure does.

### The Brain shows "Reconnecting"

The WebSocket is down. The page checks again every 30 seconds. Reload the page, and check the server log.

## Scheduled tasks

| Symptom | Check |
|---------|-------|
| Runs stay "Queued" | The `worker` service is not running. |
| Run is "Skipped" | It was more than 24 hours late, or the previous run was still active. |
| Task is paused by itself | Five failed runs in a row. Fix the cause, then enable it. |
| A schedule is refused | A schedule that fires more often than every 15 minutes is rejected (`SPARKY_SCHED_MIN_INTERVAL_SECONDS`, 900). |

## Remote MCP clients

- **Authentication fails or loops:** `SPARKY_PUBLIC_URL` must be the address the client uses, and HTTPS for anything but localhost. `SPARKY_UI_URL` must be where the consent page lives.
- **claude.ai cannot connect:** it needs a public HTTPS address, see [Connect Claude](../user-guide/connect-claude.md).
- **"rate_limited" errors:** per-user limits are 120 calls and 20 messages a minute.
- **Port 8001 appears in the metadata outside Docker:** set `SPARKY_PUBLIC_URL=http://localhost:8000`.

## Voice

| Symptom | Fix |
|---------|-----|
| The microphone is disabled with "Speech recognition not supported in this browser" | The browser lacks microphone or WebAssembly support. Use a current Chrome, Edge, Safari or Firefox. |
| Microphone permission denied | Allow the microphone for the site in your browser settings. The page must be on `http://localhost` or HTTPS. |
| The speech model never loads, or the console shows an error about `<!doctype` not being valid JSON | The download was answered by an HTML page, usually a proxy, VPN, firewall or extension that blocks `huggingface.co`. Allow the host, then reload. |
| Loading is slow and the console mentions `SharedArrayBuffer` | The page lacks the headers `Cross-Origin-Opener-Policy` and `Cross-Origin-Embedder-Policy`. It still works, more slowly. |
| A voice will not play | Download it first under Settings, General, Downloaded voices. Check the browser's storage quota. |
| Nothing is read aloud | Switch on **Auto-speak responses**. |

## Pre-commit hooks fail

```bash
pre-commit clean
pre-commit install --hook-type commit-msg
```

The only hook checks that commit messages follow [Conventional Commits](../development/contributing.md#conventional-commits).

## Still stuck

Collect `docker compose ps`, the output of `/health`, and the relevant log lines (remove any secrets), then open an issue on [GitHub](https://github.com/theD1360/sparky/issues).
