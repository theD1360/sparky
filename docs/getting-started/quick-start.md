# Quick start

This page takes you from a clean clone to a running Sparky with Docker Compose.

It needs about ten minutes plus the time to download and build the images.

## What you need

- Docker with Docker Compose v2 (the `docker compose` command).
- A Google API key from [Google AI Studio](https://aistudio.google.com/app/apikey). The default model and the embeddings use it. To use another provider instead, see [Choosing a model](choosing-a-model.md).
- `openssl` to generate secrets.

## Steps

1. Clone the repository and go into it.

    ```bash
    git clone https://github.com/theD1360/sparky.git
    cd sparky
    ```

2. Create your environment file.

    ```bash
    cp .env.example .env
    ```

3. Open `.env` and set these values. Docker Compose refuses to start without the three `OMNIROUTE_*` values, even if you never use OmniRoute.

    | Variable | Value |
    |----------|-------|
    | `GOOGLE_API_KEY` | Your Google API key. |
    | `OMNIROUTE_JWT_SECRET` | Output of `openssl rand -base64 48`. |
    | `OMNIROUTE_API_KEY_SECRET` | Output of `openssl rand -hex 32`. |
    | `OMNIROUTE_INITIAL_PASSWORD` | A password of your choice. |
    | `POSTGRES_PASSWORD` | A password of your choice. Replace the placeholder `change_this_secure_password`. If you leave the variable unset, Compose uses a default that is public in the repository. |
    | `JWT_SECRET_KEY` | Output of `openssl rand -hex 32`. This signs login tokens. |

    !!! note "JWT_SECRET_KEY is optional but recommended"
        If you leave `JWT_SECRET_KEY` empty, Sparky generates a random secret on first start and stores it in the database. Set it yourself so the secret is under your control and survives a database reset. See [Production and hardening](../operations/hardening.md#set-jwt_secret_key).

4. Optional but recommended: give the agent its tools. Without `agent/mcp.json` only the built-in `knowledge` server loads, so there is no web search, URL fetching, git or time tool, and [research mode](../user-guide/research.md) has nothing to search with.

    ```bash
    cp agent/mcp.example.json agent/mcp.json
    ```

5. Start everything. The first run builds the images.

    ```bash
    docker compose up -d
    ```

6. Create the database tables. Migrations do not run on their own. Run this once, and again after you pull a change that adds a migration.

    ```bash
    docker compose exec server sparky db migrate
    ```

    If the server logged database errors before you ran the command, restart it with `docker compose restart server worker`.

7. Check that the server is healthy.

    ```bash
    curl http://localhost:8000/health
    ```

    You should see JSON with `"status":"healthy"` and `"startup_error":null`.

8. Open [http://localhost:3000](http://localhost:3000), choose **Create an account** and register. The first account becomes the administrator. Continue with [First conversation](first-conversation.md).

## What is running

| Service | Address on your machine | Purpose |
|---------|------------------------|---------|
| `ui` | `http://localhost:3000` | The web interface (a development server with hot reload). |
| `server` | `http://localhost:8000` | The API, the WebSocket at `/ws/chat`, and the remote MCP server at `/mcp`. |
| `worker` | none | Compiles chats into knowledge, runs scheduled tasks and agent tasks. |
| `postgres` | `localhost:9433` | PostgreSQL 16 with pgvector. |
| `redis` | `localhost:6379` | Command queue, caches, live events. |
| `omniroute` | `http://localhost:20128`, this machine only | Optional gateway to many model providers. |

Postgres and Redis are published on all network interfaces by default. If this machine is reachable by others, read [Production and hardening](../operations/hardening.md) first.

## Stop and reset

```bash
docker compose down        # stop, keep your data
docker compose down -v     # stop AND delete the database, Redis data and OmniRoute data
```

!!! danger
    `docker compose down -v` deletes the `postgres_data` volume, which holds every chat, account and memory. Use it only to start over.

## If something fails

See [Troubleshooting](../operations/troubleshooting.md).
