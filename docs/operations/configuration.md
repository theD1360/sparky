# Configuration reference

This page lists every environment variable Sparky reads, with the default the code uses and the value Docker Compose passes when it differs.

Set variables in the `.env` file in the repository root (start from `.env.example`). The `server`, `worker` and `postgres` services load that file, so a variable you set there reaches the containers even if `docker-compose.yml` does not list it. After you change `.env`, apply it with `docker compose up -d server worker`. A plain `docker compose restart` keeps the old environment.

The defaults below come from the code (`agent/src`). Where Docker Compose sets a different default, the table says so. Memory limits that are constants in code, not variables, are described on [How Sparky remembers](../concepts/memory.md#configuration).

## Models and providers

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGENT_MODEL` | `gemini-2.5-flash` | Default chat model as `provider:model`. Also the default for the compiler. See [Choosing a model](../getting-started/choosing-a-model.md). |
| `SPARKY_MODEL_PROVIDER` | none | Provider for model names that have no `provider:` prefix and do not start with `gemini`. |
| `GOOGLE_API_KEY` | none | Google API key. Needed for `gemini-*` models and for the default embeddings. Compose passes it as an empty string when unset. |
| `OPENAI_API_KEY` | none | Key for `openai:` models. Compose sets it from `OMNIROUTE_API_KEY`. |
| `OPENAI_BASE_URL` | none (Compose: `http://omniroute:20128/v1`) | Endpoint for `openai:` models. `OPENAI_API_BASE` is read as a legacy alias. |
| `ANTHROPIC_API_KEY` | none | Key for `anthropic:` models. |
| `SPARKY_SUMMARY_MODEL` | derived | Model for conversation summaries. |
| `SPARKY_MODEL_CONTEXT_WINDOW` | the model's own value, else `128000` | Context window in tokens for models that do not report one. |
| `SPARKY_GEMINI_DISABLE_AFC` | `false` | `1`, `true` or `yes` turns off Gemini automatic function calling. |
| `SPARKY_GEMINI_AFC_MAX_REMOTE_CALLS` | `10` | Most automatic function calls for Gemini. |
| `SPARKY_EMBEDDING_MODEL` | `google_genai:gemini-embedding-001` | Embedding model. A name without a prefix is Google. |
| `SPARKY_EMBEDDING_DIM` | `768` | Embedding size. Migration 009 reads it once to size the column. |
| `SPARKY_COMPILER_MODEL` | `AGENT_MODEL` | Model for the background knowledge extractor. Must support tool calling. |

## Context size and summaries

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_SUMMARY_TOKEN_THRESHOLD` | `0.90` (Compose and `.env.example`: `0.85`) | Fraction of the context window at which older messages are summarized. Clamped to 0.5 to 0.95. |
| `SPARKY_TOKEN_BUDGET_PERCENT` | `0.8` | Reported token budget. Clamped to 0.1 to 1.0. Nothing uses it to trim history. See [Token budget](../concepts/token-budget.md). |

## Agent runtime, limits and approvals

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_AGENT_BACKEND` | `shell` | What the file tools act on: `shell` (real workspace and `execute`), `filesystem` (real workspace, no `execute`), `state` (virtual files). |
| `SPARKY_WORKSPACE` | `/app` | Workspace root for the file tools, `execute` and the git MCP server. |
| `SPARKY_EXECUTE_TIMEOUT` | `120` | Default seconds for one `execute` call. |
| `SPARKY_EXECUTE_MAX_OUTPUT_BYTES` | `100000` | Most output bytes captured from one `execute` call. |
| `SPARKY_APPROVE_SHELL` | `true` | Ask before every shell command. `false` runs commands without asking. |
| `SPARKY_APPROVAL_TTL_SECONDS` | `600` | Seconds a pending approval waits before it expires. |
| `SPARKY_MAX_TOOL_CALLS` | `200` | Tool calls per run of the main agent. `0` turns the limit off. |
| `SPARKY_MAX_MODEL_CALLS` | `150` | Model calls per run of the main agent. `0` turns it off. |
| `SPARKY_MAKE_PLAN_RESEARCH_BUDGET` | `6` | Tool calls a `/make-plan` turn may make before `save_plan` (a sub-agent counts as one). After that, other tools are refused until the plan is saved. `0` allows no research. |
| `SPARKY_SUBAGENT_MAX_TOOL_CALLS` | `60` | Tool calls per sub-agent run. |
| `SPARKY_SUBAGENT_MAX_MODEL_CALLS` | `40` | Model calls per sub-agent run. |
| `SPARKY_TURN_TIMEOUT_SECONDS` | `1800` | Time limit of an interactive chat turn. `0` removes it. Does not apply to MCP `send_message` turns. |
| `SPARKY_RESEARCH_TIMEOUT_SECONDS` | `10800` | Time limit of a `/research` turn. `0` removes it. |
| `SPARKY_CHECKPOINT_POOL_SIZE` | `5` | Connections in each process's checkpoint pool. Values below 2 become 2. |

## Accounts and login

| Variable | Default | Meaning |
|----------|---------|---------|
| `JWT_SECRET_KEY` | none | Signing key for login and reset tokens, at least 32 characters. If unset, too short, or an old public placeholder, Sparky generates a random secret once and stores it in the `app_secrets` table. Set it yourself to keep it under your control. See [Set `JWT_SECRET_KEY`](hardening.md#set-jwt_secret_key). |
| `JWT_ALGORITHM` | `HS256` | Signing algorithm. |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Lifetime of an access token. |
| `JWT_REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Lifetime of a refresh token. |
| `BCRYPT_ROUNDS` | `12` | bcrypt cost for password hashes. |
| `API_CORS_ORIGINS` | `http://127.0.0.1:3000,http://localhost:3000` | Comma-separated browser origins the API accepts. A single `*` turns credentials off. |

## Database and Redis

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_DB_URL` | none | PostgreSQL URL of the application database. Compose builds it from the `POSTGRES_*` values and `SPARKY_DB`. Without a PostgreSQL URL, memory is limited to the current process. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | `metamcp_db`, `metamcp_user`, `m3t4mcp` in Compose | Used by the `postgres` service and to build `SPARKY_DB_URL`. The names are historical. The default password is public in the repository: set your own. |
| `POSTGRES_HOST`, `POSTGRES_PORT` | `postgres`, `5432` | Where Compose-built `SPARKY_DB_URL` points. |
| `SPARKY_DB` | `sparky_db` | Name of the application database. Created by `agent/scripts/init-sparky-db.sql` on the first start of the Postgres volume. |
| `POSTGRES_EXTERNAL_PORT` | `9433` | Port on your machine that maps to PostgreSQL. |
| `REDIS_URL` | `redis://localhost:6379/0` in code (Compose: `redis://redis:6379/0`) | Redis for the command bus, caches and events. |
| `REDIS_EXTERNAL_PORT` | `6379` | Port on your machine that maps to Redis. |
| `REDIS_QUEUE_NAME` | `sparky:commands` | Command bus stream key. |
| `REDIS_EVENTS_CHANNEL` | `sparky:events` | Pub/sub channel for live task events. |
| `REDIS_RESOURCE_EVENTS_CHANNEL` | `sparky:resource-events` | Pub/sub channel for change signals to open browser tabs. |
| `REDIS_COMMAND_BUS_RESPONSE_TTL_SECONDS` | `3600` | Lifetime of command responses that a caller waits for. |
| `REDIS_COMMAND_BUS_VISIBILITY_TIMEOUT_SECONDS` | `900` | Idle time before another worker may reclaim an unacknowledged command. |
| `SPARKY_TEST_DB_URL` | none | Throwaway PostgreSQL database for integration tests. The name must contain `test`. See [Testing](../development/testing.md). |

## Worker

| Variable | Default | Meaning |
|----------|---------|---------|
| `WORKER_PROCESSES` | `1` | Worker processes. Default of `sparky agent worker -n`. |
| `SPARKY_RECONCILE_INTERVAL_SECONDS` | `60` | How often the worker re-dispatches stuck pending agent tasks. |
| `SPARKY_COMPILE_IDLE_SWEEP_SECONDS` | `15` | How often the worker looks for chats that went quiet. |

## Memory and learning

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_COMPILE_EVERY_TURNS` | `3` | Queue a compile every N turns of a chat. `0` turns off the periodic trigger. |
| `SPARKY_COMPILE_IDLE_SECONDS` | `60` | Also compile a chat after this many quiet seconds. `0` turns it off. |
| `SPARKY_COMPILE_MAX_ATTEMPTS` | `3` | Retries of a failed compile by the idle sweep. |
| `SPARKY_COMPILE_RETRY_DELAY_SECONDS` | `120` | Seconds before the sweep retries. |
| `SPARKY_COMPILE_MAX_PER_HOUR` | `30` | Compiles per user per hour. Beyond it they are deferred. |
| `SPARKY_COMPILE_MIN_USER_CHARS` | `20` | Skip a compile until the new messages hold this many characters you typed. |
| `SPARKY_COMPILE_LOCK_SECONDS` | `900` | Lock that stops two compiles of one chat overlapping (minimum 30). |
| `SPARKY_COMPILE_LEASE_SECONDS` | `600` | Lifetime of the "processing" marker of a compile. |
| `SPARKY_COMPILED_TTL_SECONDS` | `604800` | How long a compiled checkpoint is remembered as done. |
| `SPARKY_COMPILE_CURSOR_TTL_SECONDS` | `2592000` | How long a chat's "compiled up to here" cursor is kept. |
| `SPARKY_COMPILER_LLM_TIMEOUT_SECONDS` | `120` | Seconds for one extraction call. |
| `SPARKY_COMPILER_EMBED_TIMEOUT_SECONDS` | `60` | Seconds for one embedding batch. |
| `SPARKY_COMPILER_MAX_CHARS` | `60000` | Most characters of conversation sent to the extractor in one range. |
| `SPARKY_COMPILER_MAX_CHUNKS` | `3` | Most chunks one job processes. |
| `SPARKY_COMPILER_MAX_MESSAGE_CHARS` | `4000` | Longest single message kept for extraction. |
| `SPARKY_CONTEXT_TIMEOUT_SECONDS` | `3.0` | Time budget for building the per-turn context. |
| `SPARKY_CONTEXT_MAX_BLOCK_CHARS` | `11000` | Size cap of the per-turn context block (minimum 1000). |
| `SPARKY_CONTEXT_MIN_SIMILARITY` | `0.62` | Minimum similarity for shared knowledge to enter the context. |
| `SPARKY_PERSONA_MIN_SIMILARITY` | `0.58` | Minimum similarity for your own facts and past-chat summaries. |
| `SPARKY_SEARCH_MIN_SIMILARITY` | unset | Minimum similarity for `search_knowledge` results. When unset, the per-turn floor `SPARKY_CONTEXT_MIN_SIMILARITY` (0.62) applies. |
| `SPARKY_FORGET_MIN_SIMILARITY` | `0.65` | Minimum similarity for `forget_memory` to match by description. |
| `SPARKY_PERSONA_MIN_EVIDENCE` | `3` | Sightings an inferred persona item needs to become active. |
| `SPARKY_PERSONA_CACHE_TTL_SECONDS` | `3600` | Lifetime of the cached persona. |
| `SPARKY_CONVERSATION_MAX_NODES` | `500` | Private conversation-derived notes one user may hold. |
| `SPARKY_TRUSTED_MCP_CLIENTS` | empty | Admin override: comma-separated OAuth client ids (not names) of MCP clients that always count like your own live chats. The normal way is the per-app "Sparky learns from this app's chats" switch in Settings, Connected apps (stored per user, effective on the next turn, no restart). Not trusted by either: the MCP chat is untrusted for learning (the chat is marked tainted and self writes are refused). A chat already marked stays marked. |
| `SPARKY_FINDINGS_MAX` | `200` | Findings (`note_finding`) one user may hold. At the cap new ones are refused; old ones are never deleted automatically. |
| `SPARKY_SELF_MIN_EVIDENCE` | `2` | Distinct chats a lesson Sparky drew himself (or a fact) needs to become active. A user's own explicit note, and a view Sparky records or states himself, is active after one sighting, in a thread free of outside content. |
| `SPARKY_SELF_MAX_ITEMS` | `12` | Most lessons and facts from the self-model in each turn's context. |
| `SPARKY_SELF_MAX_VIEWS` | `10` | Most of Sparky's own views (opinions, interests, traits, values) in each turn's context: the 3 strongest always, the rest chosen for the message. |
| `SPARKY_SELF_DUP_THRESHOLD` | `0.90` | Cosine from which a new self node of the same user and kind counts as the same view and reinforces the existing one (guarded against negation, number and contrary-word differences). High on purpose: a false merge silently drops a distinct view, a missed one leaves a duplicate that `sparky db merge-self-duplicates` can clean (it judges the 0.78-0.90 band). |
| `SPARKY_SELF_SAME_CHAT_MERGE` | `0.84` | Lower cosine (clamped to 0.80-0.88) from which a new view merges into a live view of the same user and kind that was recorded from the same chat, in either path (`reflect` or the background compiler). It is one thought said twice, so it adds no node, takes no new-view slot (per turn or per day) and counts as no extra evidence. Cross-chat duplicates keep `SPARKY_SELF_DUP_THRESHOLD`. |
| `SPARKY_SELF_MAX_NODES` | `300` | Self-model items one user may hold. At the cap new ones are refused; merges into existing ones continue. |
| `SPARKY_SELF_MAX_RETIRED` | `100` | Retired views (Sparky's own views it dropped with `forget_memory`, kept with a date) one user keeps; the oldest are deleted first. They do not count toward `SPARKY_SELF_MAX_NODES`, but do count toward the daily new-view limit. |
| `SPARKY_GROUNDING_MAX_ROWS` | `2000` | Per-turn grounding rows one user keeps (which identifiers Sparky's replies cited were found in a tool result); the oldest are dropped. |
| `SPARKY_SELF_CACHE_TTL_SECONDS` | `300` | Lifetime of each user's cached self-model. |
| `SPARKY_KG_MIN_EDGE_RELEVANCE` | `0.05` | Neighbors with weaker connection strength are left out of the context. |
| `SPARKY_KG_SAME_CLAIM_THRESHOLD` | `0.72` | Cosine from which two notes of one scope that share an entity (or, for persona, the subject) are put to the model's "same claim?" question. |
| `SPARKY_KG_PRIVATE_NOTE_MERGE_THRESHOLD` | `0.80` | Lower merge bar (instead of 0.88) for a private note whose label shares most of its words with an existing one. Still needs the model's yes. |
| `SPARKY_KG_LABEL_OVERLAP` | `0.5` | Share of label words that counts as "most of its words" for the rule above (0 to 1). |
| `SPARKY_KG_ENTITY_MATCH_THRESHOLD` | `0.92` | Cosine over entity names at which a mention resolves to an existing entity, after the exact key, alias and first-name checks. |
| `SPARKY_BRAIN_SIM_THRESHOLD` | `0.6` | Similarity two items need for a computed "similar" link in the Brain. |
| `SPARKY_BRAIN_CACHE_TTL_SECONDS` | `60` | Lifetime of a cached Brain map. `0` turns the cache off. |

## Documents

Settings for the [document library](../user-guide/documents.md). None of them is set in `docker-compose.yml`; set them in `.env`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_DOCUMENTS_MAX` | `200` | Documents one user may hold. At the limit an upload is refused with `409`. An invalid value falls back to `200`. |
| `SPARKY_DOCUMENTS_OCR_MAX_PAGES` | `100` | Pages of one PDF that may be read with OCR. Needs `tesseract` on the server (the Docker image has it); without it PDFs are read from their text only. |
| `SPARKY_DOCUMENTS_OCR_SHORT_PDF_PAGES` | `10` | PDFs with at most this many pages are checked with OCR on every page, to catch fonts that drop characters. `0` turns this off. |
| `SPARKY_TESSERACT_CMD` | `tesseract` | Path of the Tesseract binary used for OCR. |
| `SPARKY_CHAT_UPLOADS_MAX` | `500` | Chat attachments one user may hold that they have not kept. They do not count toward `SPARKY_DOCUMENTS_MAX`. |
| `SPARKY_DOCUMENT_MIN_SIMILARITY` | `0.3` | Lowest vector similarity (cosine, 0 to 1) a passage needs to be returned by document search. An invalid value falls back to `0.3`. |
| `SPARKY_DOCUMENT_SEARCH_MODE` | `hybrid` | `hybrid` (vector similarity plus full-text match) or `vector`. Any other value means `hybrid`. A request can override it with `mode`. |
| `SPARKY_DOCUMENT_STORE_DIR` | `agent/uploads/documents` | Directory that holds the original files, one folder per user, each file named by its content hash. Back it up with the database; see [Database](database.md#back-up). |

## Skills

Settings for [skills](../user-guide/skills.md). Set them in `.env`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_SKILLS_DIR` | `agent/uploads/skills/server` | Folder of server skills, one folder per skill with a `SKILL.md`. Read-only to the agent. Skills in it are on for every user until they switch them off. The folder is read on every turn, so new skills appear without a restart. The admin page writes here (a new folder is built and renamed into place), so the folder must be writable by the server process; if it is not, only copying folders in by hand works. Folders whose name starts with `.` are ignored. |
| `SPARKY_SKILLS_MAX` | `50` | Skills one user can have switched on at once. |
| `SPARKY_SKILLS_USER_OVERRIDE` | `true` | `true`: a skill of a user may replace a built-in or server skill of the same name for that user. `false`: such a skill is refused when saved and never loaded. |
| `SPARKY_SKILLS_PROMPT_CHARS` | `8000` | Budget for the descriptions of skills in the agent's prompt. User skills that do not fit (least recently changed first) are left out and flagged in Settings. |
| `SPARKY_BUILTIN_SKILLS_DIR` | `agent/skills` | Folder of the built-in skills. Meant for tests; leave it alone. |

The admin's "off for everyone" switches are not environment settings: they are stored in the database (`server_settings`, key `skills.disabled`, migration 026). Scheduled tasks use the built-in and server skills that are on plus the owner's skills marked "allow in scheduled tasks".

Invalid numbers fall back to the default. The built-in and server folders and the `/skills/` paths are refused to the agent's file tools by [permission rules](../concepts/safety.md).

## Scheduled tasks

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_SCHED_SWEEP_SECONDS` | `15` | How often each worker looks for due tasks. `0` turns the sweep off. |
| `SPARKY_SCHED_MIN_INTERVAL_SECONDS` | `900` | Smallest gap between two runs of a task. |
| `SPARKY_SCHED_MISSED_GRACE` | `86400` | A run later than this is recorded as skipped. |
| `SPARKY_SCHED_RUN_TIMEOUT` | `900` | Seconds before a run is timed out. |
| `SPARKY_SCHED_BACKEND` | `filesystem` | Backend of unattended runs: `filesystem` or `state`. `shell` is changed to `filesystem`. |
| `SPARKY_SCHED_MAX_MODEL_CALLS` | `60` | Model calls per unattended run. |
| `SPARKY_SCHED_RETENTION_DAYS` | `90` | Days finished runs are kept. |
| `SPARKY_SCHED_MAX_CONCURRENT` | `2` | Scheduled runs at once per worker process. |

## Tools and MCP servers

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_MCP_TOOL_ALLOWLIST` | none | Comma-separated tool names to expose, matched against the exposed names (`fetch`, `git_status`). Empty exposes all. The server-prefix setting was removed; see [Tool names](../reference/capabilities.md#tool-names). |
| `SPARKY_MCP_PRELOAD_AT_STARTUP` | `false` | Load tools when the server starts instead of at the first chat. |
| `SPARKY_MCP_LOAD_RETRY_TTL_SECONDS` | `300` | Seconds before retrying a failed server load. |
| `SPARKY_MCP_SERVER_LOAD_TIMEOUT_SECONDS` | `120` | Seconds to wait for one MCP server to list its tools. |
| `SPARKY_MCP_SERVER_LOAD_CONCURRENCY` | `2` | MCP servers started in parallel. |
| `SPARKY_MCP_CATALOG_TIMEOUT_SECONDS` | `5` | Seconds to wait when listing prompts and resources. |
| `SPARKY_MCP_CATALOG_CONCURRENCY` | `2` | Servers queried in parallel for prompts and resources. |
| `SPARKY_MCP_ALLOWED_HOSTS` | none | `host:port` entries (port required) exempt from the private-address check of the outbound URL guard. |

## Remote MCP server

| Variable | Default | Meaning |
|----------|---------|---------|
| `SPARKY_MCP_ENABLED` | `true` | Serve `/mcp` and the OAuth routes. |
| `SPARKY_PUBLIC_URL` | `http://localhost:8001` in code (Compose: `http://localhost:${SERVER_EXTERNAL_PORT:-8000}`) | The address clients use. It is the OAuth issuer. Use HTTPS for anything but localhost. When you run `sparky chat start` outside Docker, set it to `http://localhost:8000`. |
| `SPARKY_UI_URL` | first `API_CORS_ORIGINS` entry, else `http://localhost:3000` | Where the consent page lives. |
| `SPARKY_MCP_ADMIN_TOOLS` | `false` | Offer the admin tools and the `admin` scope. |
| `SPARKY_MCP_RATE_PER_MIN` | `120` | Tool calls per user per minute. |
| `SPARKY_MCP_SEND_RATE_PER_MIN` | `20` | `send_message` calls per user per minute. |
| `SPARKY_MCP_AUDIT_RETENTION_DAYS` | `90` | Days the rows of MCP app calls are kept. `0` keeps them all. (The admin and team [audit log](../user-guide/accounts-and-admin.md#audit-log) is kept for the `audit_retention_days` server setting instead: 365 days by default, set in Admin, Settings.) |
| `SPARKY_TRUST_PROXY_HEADERS` | `false` | Record the first `X-Forwarded-For` address in audit events instead of the connecting address. Set it only behind a proxy that overwrites that header. |

## Logging

| Variable | Default | Meaning |
|----------|---------|---------|
| `LOG_DIR` | `logs` (Compose: `/app/agent/logs`) | Directory of `sparky.log`. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |

## Web UI

These are read by the React app, not by the Python code.

| Variable | Default | Meaning |
|----------|---------|---------|
| `REACT_APP_API_URL` | `http://localhost:8000` | Address of the API as the browser sees it. |
| `REACT_APP_API_HOST`, `REACT_APP_API_PORT`, `REACT_APP_WS_HOST`, `REACT_APP_WS_PORT` | derived from `REACT_APP_API_URL` | Overrides for the API and WebSocket host and port. |

## Docker Compose only

These are read by `docker-compose.yml`, not by Sparky.

| Variable | Default | Meaning |
|----------|---------|---------|
| `SERVER_EXTERNAL_PORT` | `8000` | Port on your machine for the API. If you change it, set `REACT_APP_API_URL` to match. |
| `OMNIROUTE_JWT_SECRET` | required | OmniRoute session secret. `openssl rand -base64 48`. |
| `OMNIROUTE_API_KEY_SECRET` | required | OmniRoute key secret. `openssl rand -hex 32`. |
| `OMNIROUTE_INITIAL_PASSWORD` | required | OmniRoute dashboard password. |
| `OMNIROUTE_API_KEY` | none | Key created in the OmniRoute dashboard. Passed to Sparky as `OPENAI_API_KEY`. |
| `OMNIROUTE_TAG` | `latest` | OmniRoute image tag. |
| `OMNIROUTE_EXTERNAL_PORT` | `20128` | Port on `127.0.0.1` for the OmniRoute dashboard and API. |
| `OMNIROUTE_REQUIRE_API_KEY` | `true` | Make OmniRoute require a key. |
| `OMNIROUTE_MEMORY_MB` | `1024` | OmniRoute memory setting. |

## Ignored, retired or dead

| Variable | Status |
|----------|--------|
| `SPARKY_MCP_ALLOW_PRIVATE_URLS` | Retired and ignored. Use `SPARKY_MCP_ALLOWED_HOSTS`. |
| `SPARKY_ENABLE_AGENT_LOOP` | Deprecated and ignored. The in-process agent loop is gone. Use the worker. |
| `SPARKY_REFLECT_EVERY` | Not read by any code. It was removed from `.env.example` but older `.env` files and the Compose file may still set it. |
| `SPARKY_TOOL_CACHE_TTL` | Listed on the admin page, but nothing reads it. |
| `DATABASE_PATH`, `DATABASE_URL`, `METAMCP_API_KEY`, `GEMINI_API_KEY` | Legacy names. Do not use them. |
| `SPARKY_DB` | Used only by Compose and the init script, not by the Python code. |
