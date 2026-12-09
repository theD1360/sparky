# CLI reference

This page lists every `sparky` command with its options.

The command is installed with the backend (`poetry install` in `agent/`). In Docker, run it as `docker compose exec server sparky ...`.

Run `sparky --help` or `sparky <group> --help` to see the options your version offers. The `sparky` command loads your `.env` file and logs to `sparky.log` like the server.

Groups: `chat`, `client`, `agent`, `db`, `user`, `docs`, `documents`. Single commands: `generate`, `list-models`, `test`, `version`, `mcp`. The package also installs `sparky-postinstall`, which runs the database migrations.

## `sparky chat`

Run the chat server (the REST API and the WebSocket). In Docker, Compose starts it with `uvicorn servers.chat:app` and you do not need these commands.

### `sparky chat start`

```bash
sparky chat start [--host TEXT] [--port INTEGER] [--daemon] [--pidfile TEXT]
```

| Option | Default | Meaning |
|--------|---------|---------|
| `--host` | `127.0.0.1` | Address to bind. Docker binds `0.0.0.0` through uvicorn. |
| `--port` | `8000` | Port to bind. |
| `--daemon` | off | Run in the background. |
| `--pidfile` | `sparky-chat.pid` | PID file. |

Background work needs a separate worker, see [`sparky agent worker`](#sparky-agent).

### `sparky chat stop`

```bash
sparky chat stop [--pidfile TEXT]
```

Stops the server named by the PID file.

### `sparky chat restart`

```bash
sparky chat restart [--host TEXT] [--port INTEGER] [--daemon] [--pidfile TEXT]
```

Same options as `start`.

## `sparky client`

### `sparky client start`

```bash
sparky client start [--host TEXT] [--port INTEGER] [--personality TEXT] [--session-id TEXT]
```

Starts the terminal chat client. Defaults: host `127.0.0.1`, port `8000`. See [Text client](text-client.md).

## `sparky agent`

Background work and agent tasks.

### `sparky agent status`

Prints the number of agent tasks that are pending, in progress, completed and failed.

### `sparky agent stats`

Prints the same task counts. (An older "agent loop" section only appears if the numbers include one, which no current code produces.)

### `sparky agent worker`

```bash
sparky agent worker [--workers INTEGER] [--queue-name TEXT] [--redis-url TEXT] [--no-scheduled-tasks]
```

| Option | Default | Meaning |
|--------|---------|---------|
| `--workers`, `-n` | `1` | Worker processes. |
| `--queue-name` | `REDIS_QUEUE_NAME` | Redis stream key override. |
| `--redis-url` | `REDIS_URL` | Redis URL override. |
| `--no-scheduled-tasks` | off | Turn off the scheduled-task sweep in this worker. |

Equivalent: `python -m commands.worker -n 1`. See [Background worker](../concepts/background-worker.md).

### `sparky agent tasks`

Manage agent tasks, the one-off background jobs the worker runs.

| Command | Options | Purpose |
|---------|---------|---------|
| `tasks list` | `--status/-s` (`pending`, `in_progress`, `completed`, `failed`), `--limit/-l` | List tasks. |
| `tasks add INSTRUCTION` | `--metadata/-m key=value` (repeatable), `--chat/-c CHAT_ID` | Queue a task. With `--chat` it runs in that chat. |
| `tasks get TASK_ID` | none | Show one task. |
| `tasks update TASK_ID` | `--status/-s`, `--instruction/-i`, `--metadata/-m`, `--response/-r`, `--error/-e` | Change fields of a task. |
| `tasks delete TASK_ID` | `--force/-f` | Delete a task (asks first without `--force`). |
| `tasks clear` | `--status/-s`, `--created-before`, `--created-after` (ISO dates), `--metadata/-m`, `--all`, `--force/-f` | Delete many tasks. Without any filter you must pass `--all`. |

```bash
sparky agent tasks add "Review the codebase" --metadata priority=high
sparky agent tasks list --status pending --limit 10
sparky agent tasks clear --status failed --created-before 2026-01-01
```

## `sparky db`

Database and memory maintenance. Needs `SPARKY_DB_URL`.

| Command | Options | Purpose |
|---------|---------|---------|
| `db migrate` | none | Apply pending Alembic migrations, then create or update the LangGraph checkpoint tables. Run after every pull that adds a migration. |
| `db init` | none | Same as `migrate`, then print the current revision. |
| `db status` | none | Show the current revision and whether migrations are pending. |
| `db current` | none | Show the current revision. |
| `db history` | none | Show the migration history. |
| `db downgrade REVISION` | none | Downgrade to a revision. Migration 010 cannot be undone. |
| `db create MESSAGE` | `--autogenerate/--no-autogenerate` | Create a new migration (development). |
| `db backfill-embeddings` | `--limit N` (50), `--all` | Embed knowledge items that have no embedding, such as migrated rows. With `--all` it repeats until a batch embeds nothing. |
| `db merge-persona-duplicates` | `--user-id ID` (required), `--dry-run` | Merge exact-label duplicate persona items of one user (see also `merge-duplicates`). |
| `db backfill-entities` | `--user-id ID` (required), `--dry-run` | Give a user's existing notes their entities: a model pass over the notes in batches, each name checked against the note's own text. Idempotent; scanned notes are skipped. Needs the compiler model. `--dry-run` reports what it would create. |
| `db merge-duplicates` | `--user-id ID` (required), `--dry-run`, `--apply` | Merge a user's duplicate notes and entities: exact-label persona duplicates, entities with the same key or alias, and notes the model judges to state the same claim. A failing model merges nothing. Idempotent. Summaries that repeat one line are only counted unless `--apply` is given; a line with a different number or negation is never treated as a repeat. |
| `db merge-self-duplicates` | `--user-id ID` (default: every user), `--apply` | Merge near-duplicate self-model nodes (same user, same kind, no negation, number or contrary-word mismatch) into the oldest, uniting the chats that back them and keeping text the user stated over a reflection's. A pair is skipped (and reported) when the merge would make text from a chat with outside content active. Pairs above `SPARKY_SELF_DUP_THRESHOLD` (0.90) merge; pairs from 0.78 up merge only when the same-claim model says so (a failing model merges nothing). Dry run unless `--apply`; prints counts and ids only. Idempotent. |
| `db clean-empty-legacy` | `--dry-run` | Delete empty shared concepts left by the old-graph migration (blank summary, no edge, no sources). |
| `db outside-view` | `--user ID_OR_EMAIL` (required), `--chats N` (default 12, `SPARKY_OUTSIDE_VIEW_CHATS`), `--dry-run` | Run the blind outside-view reviewer for one user, inline: a separate model reads their recent chats (their own messages and the assistant's final replies only) and describes the assistant's habits without seeing its self-model. Observations are stored apart from the self-model and never change a view. Prints counts and ids only. The dry run still calls the model but stores nothing. |
| `db compile-history` | `--user-id ID`, `--limit N`, `--dry-run` | Compile existing chats into memory, oldest first. Safe to repeat. |

## `sparky user`

Manage accounts directly in the database.

| Command | Options | Purpose |
|---------|---------|---------|
| `user list` | `--limit/-n N` (100), `--active-only` | List users. |
| `user info USERNAME_OR_EMAIL` | none | Show one user. |
| `user set-password USERNAME_OR_EMAIL` | `--password/-p TEXT` (at least 8 characters; prompts if omitted) | Reset a password without the old one. |
| `user assign-role USERNAME_OR_EMAIL ROLE` | none | Give a role such as `admin` or `user`. |

## `sparky docs`

Generated documentation. Needs no database or network.

| Command | Options | Purpose |
|---------|---------|---------|
| `docs self-sheet` | `--write`, `--check` | The ["How Sparky works"](how-sparky-works.md) sheet, built from the live code. With no option it prints the sheet. `--write` regenerates `docs/reference/how-sparky-works.md`; `--check` exits 1 with the command to run when the committed file no longer matches the code (a unit test runs the same check in CI). Run `cd agent && sparky docs self-sheet --write` after you change a limit, a tool or its description, and commit the result. |

## `sparky documents`

| Command | Options | What it does |
|---|---|---|
| `documents reextract` | `--user ID`, `--ext .pdf`, `--dry-run` | Rebuilds the passages of stored documents from their original files (after text extraction improves). The document keeps its id, so collections, team sharing and Brain links stay. Prints one line per document with the old and new passage count. Skips documents without a stored original, plans, generated documents and images. `--dry-run` parses and counts but writes nothing. |

## `sparky chats`

| Command | Options | What it does |
|---|---|---|
| `chats reindex` | `--user ID`, `--chat ID`, `--dry-run` | Rebuilds the passages `search_chats` and `read_chat` read from the stored chats (new turns are indexed when a chat is compiled, so this is for backfilling older chats or after changing the embedding model). Prints one line per chat with its turns and passages. Skips delegate chats and chats with learning turned off. `--dry-run` counts but writes nothing. |

## Single commands

| Command | Purpose |
|---------|---------|
| `sparky generate PROMPT [--model/-m TEXT] [--output/-o FILE]` | Generate one response without chat history. Default model is `AGENT_MODEL`. |
| `sparky list-models` | List the models the configured providers offer. |
| `sparky test` | Check your setup: `.env` exists, `GOOGLE_API_KEY` is set, the orchestrator starts and answers. It requires `GOOGLE_API_KEY`. |
| `sparky version` | Print the version. |
| `sparky mcp ACTION [--config/-c PATH]` | Legacy helper for a local MCP config file named `badmcp.json`. Actions: `list`, `create`, `show`. Sparky's servers are configured in `agent/mcp.json` on the admin page instead. |
