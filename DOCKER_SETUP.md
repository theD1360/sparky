# Docker Development Setup

This guide explains how to run Sparky using Docker Compose for development.

## Prerequisites

- Docker and Docker Compose installed
- Google API Key from [Google AI Studio](https://makersuite.google.com/app/apikey)

## Quick Start

1. **Create environment file**

   Create a `.env` file in the project root with your configuration:

   ```env
   # Required: Google API Key for Gemini AI
   GOOGLE_API_KEY=your_api_key_here

   # Required by docker compose (see .env.example for how to generate them)
   OMNIROUTE_JWT_SECRET=
   OMNIROUTE_API_KEY_SECRET=
   OMNIROUTE_INITIAL_PASSWORD=

   # Optional: Model configuration
   AGENT_MODEL=gemini-2.0-flash

   # Optional: Memory settings (see agent/docs/architecture/two_tier_memory.md)
   SPARKY_COMPILE_EVERY_TURNS=8
   SPARKY_COMPILER_MODEL=

   # Optional: Logging
   LOG_DIR=logs
   ```

2. **Start the services**

   ```bash
   docker-compose up
   ```

   Or run in detached mode:

   ```bash
   docker-compose up -d
   ```

3. **Run the database migrations**

   Migrations are not run automatically. Once the `server` container is up, run:

   ```bash
   docker-compose exec server sparky db migrate
   ```

   This applies the Alembic migrations and creates the LangGraph checkpoint tables.
   Run it again after pulling a change that adds a migration. Migration 009 reads
   `SPARKY_EMBEDDING_DIM` (default 768) once to size the `kg_nodes.embedding` column,
   so set it before the first run. Migration 010 permanently moves legacy
   knowledge and deletes legacy memory rows; back up the database first if you
   have data you care about. See
   [Two-tier memory](agent/docs/architecture/two_tier_memory.md).

4. **Access the server**

   The server will be available at `ws://localhost:8000/ws/chat`

## Services

### Server Service

- **Container**: `sparky-server`
- **Port**: 8000
- **Features**: WebSocket chat API + Redis subscriber for live task updates
- **Command**: `uvicorn servers.chat:app --host 0.0.0.0 --port 8000`

### Worker Service

- **Service**: `worker` (scalable; no fixed container name)
- **Features**: Consumes `RunAgentTask` and `CompileGraph` commands from Redis (the latter compiles chat checkpoints into the knowledge graph); runs scheduled tasks
- **Command**: `python -m commands.worker -n ${WORKER_PROCESSES:-1}`

### OmniRoute Service
- **Image**: `diegosouzapw/omniroute` — an OpenAI-compatible AI gateway
- **Port**: 20128 (dashboard and `/v1` API, published on `127.0.0.1` only)
- **Volume**: `omniroute_data` (provider connections and API keys)
- **Required `.env` values**: `OMNIROUTE_JWT_SECRET`, `OMNIROUTE_API_KEY_SECRET`,
  `OMNIROUTE_INITIAL_PASSWORD` (`docker compose` refuses to start without them)

To route the agent through it:
1. Open http://localhost:20128, sign in with `OMNIROUTE_INITIAL_PASSWORD`, and connect a provider.
2. Copy an API key from Dashboard → Endpoints into `OMNIROUTE_API_KEY` in `.env`.
3. Set `AGENT_MODEL=openai:auto` (or `openai:<provider>/<model>`) and restart `server` and `worker`.

The server and worker reach it at `http://omniroute:20128/v1` (`OPENAI_BASE_URL`).
With a `gemini-*` `AGENT_MODEL` the agent still calls Google directly. Embeddings
use Google (`GOOGLE_API_KEY`) unless `SPARKY_EMBEDDING_MODEL` is changed.

### Redis Service

- **Container**: `sparky-redis` (image `redis:8-alpine`, started with `--appendonly yes`)
- **Port**: 6379 (host `${REDIS_EXTERNAL_PORT:-6379}`)
- **Volume**: `redis_data` mounted at `/data`
- **Role**: Command bus queue, task event pub/sub, and memory bookkeeping (persona cache, compile cursors and idempotency keys)
- **Upgrading from Redis 7**: the old service had no volume, so the new container starts with an empty Redis. Queued commands are lost (pending tasks are re-dispatched by the worker from Postgres) and compile cursors and idempotency keys start fresh.

## Development Workflow

### Live Reload

Changes to Python files under the mounted project tree are picked up after container restart (or uvicorn reload if enabled).

### Viewing Logs

```bash
# View all logs
docker-compose logs -f

# View server logs only
docker-compose logs -f server

# View worker logs only
docker-compose logs -f worker
```

### Restarting Services

```bash
# Restart both services
docker-compose restart

# Restart server only
docker-compose restart server

# Restart worker only
docker-compose restart worker
```

### Stopping Services

```bash
# Stop all services
docker-compose down

# Stop and remove volumes (this also deletes postgres_data, including sparky_db,
# and redis_data)
docker-compose down -v
```

## Agent tools and workspace

The server and worker mount the repository at `/app` (`SPARKY_WORKSPACE`). The
agent's built-in file tools and `execute` operate on that directory, so it can read
and edit the code in the bind mount and run commands in the container.
`SPARKY_AGENT_BACKEND` (set it in `.env`) changes this: `shell` (default),
`filesystem` (file tools only, no `execute`) or `state` (virtual files). The file
tools cannot write `.env*`, `.git`, `agent/mcp.json` or database/migration files
(`execute` is not covered by those rules). Tool/model call limits and the other
variables are listed in `.env.example` and `agent/docs/core/agent_runtime.md`.
Environment changes need `docker compose up -d server worker` (a plain `restart`
keeps the old environment); code changes need only `docker compose restart server worker`.

## Shared Data

The following directories and files are shared between services:

- `./src` - Source code (mounted for live reload)
- `./prompts` - Prompt templates
- `./logs` - Application logs
- `./mcp.json` - MCP configuration (read-only)
- `./scheduled_tasks.yaml` - Scheduled tasks configuration (read-only)

## Troubleshooting

### Permission Issues

If you encounter permission issues with the logs:

```bash
sudo chown -R $USER:$USER logs/
```

### Port Already in Use

If port 8000 is already in use, modify the port mapping in `docker-compose.yml`:

```yaml
ports:
  - "8001:8000"  # Change 8001 to your preferred port
```

### Rebuilding After Dependency Changes

After updating `pyproject.toml` or `poetry.lock`:

```bash
docker-compose build
docker-compose up
```

### Connecting Client

To connect a client to the Docker server:

```bash
# From host machine
poetry run sparky client start-client --host localhost --port 8000

# Or use the example client
poetry run python examples/simple_chat.py
```

## Health Check

The server includes a health check endpoint. Verify it's running:

```bash
curl http://localhost:8000/health
```

## Production Considerations

This setup is optimized for **development only**. For production:

1. Remove the `--reload` flag from uvicorn
2. Use production-grade WSGI server
3. Set up proper secrets management
4. Configure proper logging and monitoring
5. Use Docker secrets instead of environment variables
6. Set up proper database backups

