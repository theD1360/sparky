# Docker Compose services and ports

This page describes each service in `docker-compose.yml`, the ports and volumes it uses, and the everyday commands for running the stack.

For first-time setup see the [quick start](../getting-started/quick-start.md).

The Compose file is a development setup. It mounts the source tree into the containers and runs the web UI as a development server. See [Production and hardening](hardening.md) for what to change before you expose it.

## Services

| Service | Container | Host port | Image or build | Role |
|---------|-----------|-----------|----------------|------|
| `ui` | `sparky-ui-dev` | `3000` | built from `web_ui/Dockerfile.dev` (Node 20) | React development server with hot reload. |
| `server` | `sparky-server` | `8000` (`SERVER_EXTERNAL_PORT`) | built from `Dockerfile` (Python 3.13) | Runs `uvicorn servers.chat:app --host 0.0.0.0 --port 8000`: REST API, WebSocket `/ws/chat`, remote MCP server `/mcp`. |
| `worker` | none (scalable) | none | same image as `server` | Runs `python -m commands.worker -n ${WORKER_PROCESSES:-1}`: compile jobs, scheduled tasks, agent tasks. |
| `omniroute` | `sparky-omniroute` | `127.0.0.1:20128` (`OMNIROUTE_EXTERNAL_PORT`) | `diegosouzapw/omniroute` | OpenAI-compatible gateway to many model providers. Optional to use, but required to start because of its secrets. |
| `redis` | `sparky-redis` | `6379` (`REDIS_EXTERNAL_PORT`) | `redis:8-alpine`, `--appendonly yes` | Command queue, caches, live events. |
| `postgres` | `sparky-pg` | `9433` (`POSTGRES_EXTERNAL_PORT`) | `pgvector/pgvector:pg16` | The database. |

Startup order: `postgres` and `redis` must be healthy before `server` and `worker` start; `server` must be healthy before `ui` starts. The server health check calls `GET /health` every 30 seconds.

!!! warning "Published ports"
    Only OmniRoute is bound to `127.0.0.1`. PostgreSQL (`9433`), Redis (`6379`), the API (`8000`) and the UI (`3000`) are published on all network interfaces. Redis has no password. See [Production and hardening](hardening.md).

## Volumes

| Volume | Holds |
|--------|-------|
| `postgres_data` | The databases `sparky_db` (and the legacy `metamcp_db`). **Do not rename or remove it.** |
| `redis_data` | Redis append-only file. |
| `omniroute_data` | OmniRoute provider connections and API keys. |
| `ui_node_modules` | Linux `node_modules` for the UI container. |

`./` (the repository) is mounted at `/app` in `server` and `worker`, with working directory `/app/agent`. That is why code changes need only a restart, why `agent/mcp.json` is read from the host, and why the agent's file tools operate on your checkout (see [Safety](../concepts/safety.md)).

## Everyday commands

```bash
docker compose up -d                  # start everything
docker compose ps                     # status and health
docker compose logs -f server         # follow one service (also: worker, ui, postgres)
docker compose restart server worker  # after a code change
docker compose up -d server worker    # after a .env change (restart keeps the old environment)
docker compose build                  # after a dependency change in pyproject.toml
docker compose down                   # stop, keep data
```

!!! danger
    `docker compose down -v` also deletes `postgres_data`, `redis_data` and `omniroute_data`. That erases every chat, account and memory. Use it only to start from nothing.

To run a command in the stack, for example the CLI:

```bash
docker compose exec server sparky --help
docker compose exec server sparky db migrate
```

To give the worker more capacity, raise `WORKER_PROCESSES` in `.env` or scale the service (`docker compose up -d --scale worker=2`).

## Change the API port

Set `SERVER_EXTERNAL_PORT` in `.env`, and set `REACT_APP_API_URL` to the same port (for example `http://localhost:8001`). The container always listens on 8000. Add the UI origin to `API_CORS_ORIGINS` if you serve the UI from another address.

## Health check

```bash
curl http://localhost:8000/health
```

The answer is `{"status":"healthy","service":"sparky-server","startup_error":...}`. The status stays `healthy` even if startup failed. Read `startup_error`: it holds the reason when the server could not initialize.

## Serve a built UI instead of the development server

The chat server serves a built UI at `/` when one exists in `agent/src/client/web_ui`. Build and copy it with:

```bash
make build-ui
make deploy-ui
```

The Compose `ui` service always runs the development server. For a deployment, build the UI as above, start only the other services with `docker compose up -d server worker`, and open the API address (`http://localhost:8000`) instead of port 3000.

## Redis 7 to 8

Redis moved from 7 (no volume) to 8 with append-only persistence in `redis_data`. A container started from the old setup begins with an empty Redis: queued commands are lost (pending agent tasks are re-dispatched from Postgres), and compile cursors and idempotency keys restart. A chat's next compile then reads its whole checkpoint (up to the last 60000 characters), and an already compiled checkpoint may reinforce its links a second time.

## Compose file notes

- The file still starts with `version: '3.8'`. Compose v2 ignores it and prints a warning. The warning is harmless.
- The `ui_node_modules` comment mentions an old volume name (`badrobot_ui_node_modules`). To reset the UI's modules, run `docker compose down`, then `docker volume ls`, and remove the volume that ends in `ui_node_modules`.
- The Compose project sets the container names listed above, so only one stack can run per Docker host.
