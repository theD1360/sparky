# Local development without Docker

This page shows how to run the Sparky backend and web UI directly on your machine, using Docker only for PostgreSQL and Redis.

## Requirements

- Python 3.13 or newer and [Poetry](https://python-poetry.org/docs/#installation).
- Node.js 20 (the version the development container uses) and npm.
- Docker, for PostgreSQL with pgvector and for Redis.
- `uv` (`uvx`) on your `PATH`, if you use the MCP servers in `agent/mcp.example.json`.

## Backend

1. Start the databases and create your environment file.

    ```bash
    cp .env.example .env
    docker compose up -d postgres redis
    ```

    `docker compose up` needs the three `OMNIROUTE_*` values in `.env` even when you start only `postgres` and `redis`, because Compose reads all variables of the file. Fill them in as described in the [quick start](quick-start.md).

2. In `.env`, point the connection settings at your machine instead of the Compose service names:

    ```text
    POSTGRES_HOST=localhost
    POSTGRES_PORT=9433
    REDIS_URL=redis://localhost:6379/0
    ```

    `SPARKY_DB_URL` in `.env.example` is built from the `POSTGRES_*` values. Also set `GOOGLE_API_KEY` and `JWT_SECRET_KEY`. If you use the [remote MCP server](../user-guide/connect-claude.md), set `SPARKY_PUBLIC_URL=http://localhost:8000`: the code default is port 8001, and only Docker Compose overrides it.

3. Install and migrate.

    ```bash
    cd agent
    poetry install
    poetry run sparky db migrate
    ```

4. Start the chat server and, in a second terminal, the worker.

    ```bash
    poetry run sparky chat start
    ```

    ```bash
    poetry run sparky agent worker
    ```

    `sparky chat start` listens on `127.0.0.1:8000` by default. Use `--host 0.0.0.0` only if you mean to expose it.

!!! note
    The `sparky` command loads the `.env` file with python-dotenv, searching upward from its own location. Run the commands from the `agent` directory so relative paths such as `logs` and `uploads` resolve there.

## Web UI

```bash
cd web_ui
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

Open [http://localhost:3000](http://localhost:3000). The UI calls the API directly. The API allows the origin `http://localhost:3000` through `API_CORS_ORIGINS`. The development server adds only the cross-origin isolation headers (`web_ui/src/setupProxy.js`). It does not proxy API calls.

## Serve the built UI from the API

For a single-process setup, build the UI and copy it where the chat server looks for it:

```bash
make build-ui
make deploy-ui
```

`make build-ui` runs `npm run build` in `web_ui`. `make deploy-ui` copies `web_ui/build` to `agent/src/client/web_ui`, and the chat server then serves it as a single-page app at `/`. `make clean` removes both build folders. Run `make help` to list the targets.

## Next

- [Testing](../development/testing.md)
- [Code map](../development/code-map.md)
- [Contributing](../development/contributing.md)
