# Sparky

Sparky is a self-hosted AI assistant with a web interface. It keeps every conversation, learns from them in the background, and uses what it learned to answer you better over time.

![The Brain map, which shows what Sparky has learned](docs/assets/screenshots/brain-overview.png)

## What it does

- **Chats with tools.** Sparky is a [Deep Agents](https://github.com/langchain-ai/deepagents) agent. It plans, reads and edits files in its workspace, runs shell commands, searches the web, and shows each step.
- **Asks before it acts.** Shell commands, git changes and edits to sensitive files wait for your approval. Scheduled and remote runs have nobody to ask, so they reject those actions.
- **Learns in the background.** A worker turns your chats into a knowledge graph in PostgreSQL with pgvector. Facts about you stay private to you. Cited knowledge is shared between users.
- **Knows the people and projects behind your notes.** Notes link to the person, project or product they are about, so a message that names one brings back everything known about it. Restated notes merge instead of piling up.
- **Shows what it knows.** The Brain page draws the graph live, with a panel of everything known about each person or project, and lets you delete anything. You can tell Sparky to remember or forget something, or switch learning off for one chat.
- **Tells you when it replied.** Chats with replies you have not seen get a dot in the sidebar, and a toast announces a new message in a chat that is not open.
- **Answers from your documents.** Upload PDFs, Word files and text, or attach them in chat. Sparky searches them and cites the passage it used, like `[handbook.md §2]`. Your documents stay private to you.
- **Researches, schedules, speaks.** `/research <question>` returns a report with cited sources. Scheduled tasks run a prompt on a timetable. Speech input and output run in the browser.
- **Works with any model.** Google Gemini by default, or any provider through the bundled OmniRoute gateway.
- **Speaks MCP both ways.** Sparky uses MCP tool servers, and it is a remote MCP server that Claude Code or claude.ai can connect to with OAuth.

## Quick start

You need Docker with Compose v2, a [Google API key](https://aistudio.google.com/app/apikey) and `openssl`.

1. Clone the repository and create your environment file.

    ```bash
    git clone https://github.com/theD1360/sparky.git
    cd sparky
    cp .env.example .env
    ```

2. Edit `.env` and set these values. Compose refuses to start without the three `OMNIROUTE_*` values.

    | Variable | Value |
    |----------|-------|
    | `GOOGLE_API_KEY` | Your Google API key. |
    | `POSTGRES_PASSWORD` | A password of your choice. |
    | `JWT_SECRET_KEY` | Output of `openssl rand -hex 32`. Recommended. If you leave it empty, Sparky generates and stores one. |
    | `OMNIROUTE_JWT_SECRET` | Output of `openssl rand -base64 48`. |
    | `OMNIROUTE_API_KEY_SECRET` | Output of `openssl rand -hex 32`. |
    | `OMNIROUTE_INITIAL_PASSWORD` | A password of your choice. |

3. Add the web search, fetch, git and time tools, start the stack, and create the database tables.

    ```bash
    cp agent/mcp.example.json agent/mcp.json
    docker compose up -d
    docker compose exec server sparky db migrate
    ```

4. Open [http://localhost:3000](http://localhost:3000), choose **Create an account**, and register. The first account becomes the administrator.

| Service | Address |
|---------|---------|
| Web UI | http://localhost:3000 |
| API, WebSocket and remote MCP | http://localhost:8000 |
| Health check | http://localhost:8000/health |
| OmniRoute dashboard (this machine only) | http://localhost:20128 |

The [quick start](https://thed1360.github.io/sparky/getting-started/quick-start/) has the same steps with checks and troubleshooting.

## Before you share the server

Before anyone else can reach the server, set a strong `POSTGRES_PASSWORD` (its fallback is public), close the PostgreSQL and Redis ports, and read [Production and hardening](https://thed1360.github.io/sparky/operations/hardening/). Registration is open. The WebSocket still accepts a connection that names a `user_id` without a token, so do not expose the server to untrusted networks yet.

## Documentation

The full documentation is at **https://thed1360.github.io/sparky/**. Its source is in [`docs/`](docs/).

| | |
|---|---|
| [Getting started](https://thed1360.github.io/sparky/getting-started/quick-start/) | Install, first account, choosing a model |
| [User guide](https://thed1360.github.io/sparky/user-guide/chat/) | Chat, approvals, research, documents, Brain, scheduled tasks, connecting Claude |
| [Worked examples](https://thed1360.github.io/sparky/examples/) | Eleven tasks, step by step |
| [Concepts](https://thed1360.github.io/sparky/concepts/architecture/) | Architecture, memory, safety, Deep Agents |
| [Operations](https://thed1360.github.io/sparky/operations/configuration/) | Configuration reference, Docker, backups, hardening |
| [Reference](https://thed1360.github.io/sparky/reference/cli/) | CLI, HTTP API, WebSocket, MCP server |

## Development

Run the backend and web UI without Docker. PostgreSQL and Redis still run in Docker.

```bash
docker compose up -d postgres redis
cd agent
poetry install
poetry run sparky db migrate
poetry run sparky chat start          # API on 127.0.0.1:8000
poetry run sparky agent worker        # in a second terminal
```

```bash
cd web_ui
npm install
REACT_APP_API_URL=http://localhost:8000 npm start
```

Set the connection values in `.env` first. [Local development](https://thed1360.github.io/sparky/getting-started/local-development/) lists them. [Contributing](https://thed1360.github.io/sparky/development/contributing/) gives the conventions, and [Testing](https://thed1360.github.io/sparky/development/testing/) the test commands.

```text
agent/        Python backend (FastAPI, Deep Agents, worker, CLI) and its tests
web_ui/       React web interface
docs/         Documentation source (MkDocs Material)
docker-compose.yml, Dockerfile, .env.example
```

## License

Sparky is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE). You may use, copy, modify and share it for any noncommercial purpose, as long as you keep the license terms and the `Required Notice:` line from `LICENSE` with every copy (that line is the attribution). Commercial use needs a separate license from the copyright holder, Diego Alejos: see [COMMERCIAL.md](COMMERCIAL.md). Versions published before this change remain available under the MIT License.
