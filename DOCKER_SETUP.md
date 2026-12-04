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

   # Optional: Model configuration
   AGENT_MODEL=gemini-2.0-flash

   # Optional: Knowledge graph settings
   SPARKY_SUMMARY_EVERY=5
   SPARKY_REFLECT_EVERY=10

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

3. **Access the server**

   The server will be available at `ws://localhost:8000/ws/chat`

## Services

### Server Service

- **Container**: `sparky-server`
- **Port**: 8000
- **Features**: WebSocket chat API + Redis subscriber for live task updates
- **Command**: `uvicorn servers.chat:app --host 0.0.0.0 --port 8000`

### Worker Service

- **Service**: `worker` (scalable; no fixed container name)
- **Features**: Consumes `RunAgentTask` commands from Redis; runs scheduled tasks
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

- **Container**: `sparky-redis`
- **Port**: 6379 (host `${REDIS_EXTERNAL_PORT:-6379}`)
- **Role**: Command bus queue + task event pub/sub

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

# Restart agent only
docker-compose restart agent
```

### Stopping Services

```bash
# Stop all services
docker-compose down

# Stop and remove volumes
docker-compose down -v
```

## Shared Data

The following directories and files are shared between services:

- `./src` - Source code (mounted for live reload)
- `./prompts` - Prompt templates
- `./knowledge_graph.db` - SQLite database
- `./logs` - Application logs
- `./mcp.json` - MCP configuration (read-only)
- `./scheduled_tasks.yaml` - Scheduled tasks configuration (read-only)

## Troubleshooting

### Permission Issues

If you encounter permission issues with the database or logs:

```bash
sudo chown -R $USER:$USER logs/ knowledge_graph.db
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

