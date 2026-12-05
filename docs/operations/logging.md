# Logging and monitoring

This page explains where Sparky writes logs, how to change the level, which loggers carry audit information, and how to check that the system is healthy.

## Where logs go

Every Sparky process logs to two places:

- **The console**, in colour, through the `rich` library. In Docker, read it with `docker compose logs`.
- **A rotating file** `sparky.log` in the log directory. Each file holds up to 5 MB and 5 old files are kept.

```bash
docker compose logs -f server
docker compose logs -f worker
docker compose exec server tail -n 100 /app/agent/logs/sparky.log
```

Because the repository is mounted into the containers, the files are also in `agent/logs/` on the host.

| Variable | Default | Meaning |
|----------|---------|---------|
| `LOG_DIR` | `logs` (Compose: `/app/agent/logs`) | Directory of `sparky.log`. It is created if missing. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. An invalid value falls back to `INFO` with a warning. |

Apply a change with `docker compose up -d server worker`.

## Audit loggers

| Logger | What it records |
|--------|-----------------|
| `sparky.approvals` | One line for every approval request and decision: user, chat, run, decision, who decided, a SHA-256 prefix and the first 200 characters of the command. |
| `sparky.mcp.audit` | One line for every remote MCP tool call. The same calls are stored in the `mcp_audit` table with arguments redacted. |

Turns log the length of messages, not their text.

## Health

```bash
curl http://localhost:8000/health
```

The answer includes `startup_error`. If it is not `null`, the server could not initialize and the message says why. Docker Compose runs the same check every 30 seconds.

On the admin page, **System info** shows uptime, memory, disk and active connections, and **Cache management** shows how many tool servers are loaded (see [Accounts, roles and the admin page](../user-guide/accounts-and-admin.md#the-admin-page)).

With admin MCP tools enabled (`SPARKY_MCP_ADMIN_TOOLS=true`), an admin client can read scrubbed log lines through the `get_logs` tool.

## What to watch

- Repeated `startup_error` or database errors in the server log: run `sparky db migrate` and check PostgreSQL.
- Worker log lines about compile failures: the model or the embedding provider is failing. See [How Sparky remembers](../concepts/memory.md#failure-behaviour).
- Scheduled runs that fail five times are paused. The Tasks page shows them.
- Disk use of `postgres_data` and `agent/logs`.
