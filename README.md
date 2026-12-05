# Sparky

Sparky is a self-hosted AI assistant with a web interface. It keeps every conversation, learns from them in the background, and uses what it learned to answer you better over time.

![The Brain map, which shows what Sparky has learned](docs/assets/screenshots/brain-overview.png)

## What it does

- **Chat with tools.** Sparky is a [Deep Agents](https://github.com/langchain-ai/deepagents) agent. It plans, reads and edits files in its workspace, runs shell commands, searches the web, and shows each step as it works.
- **Asks before it acts.** Shell commands, git changes and edits to sensitive files wait for your approval. Scheduled and remote runs have nobody to ask, so they reject those actions.
- **Learns in the background.** A worker reads your chats and builds a knowledge graph in PostgreSQL with pgvector. Preferences and facts about you are private to you. Cited knowledge is shared between users.
- **A map of what it knows.** The Brain page draws the graph live, shows how strong each connection is, and lets you delete anything you do not want kept.
- **You stay in control of learning.** Tell it to remember or forget something, or switch off learning for one chat.
- **Research mode.** `/research <question>` delegates web searching to a helper and returns a report with cited sources.
- **Scheduled tasks.** Run a prompt on a schedule, such as every weekday at 8:00, and read the result in a chat.
- **Any model.** Google Gemini by default, or any provider through the bundled OmniRoute gateway.
- **MCP both ways.** Sparky uses MCP tool servers, and it is itself a remote MCP server that Claude Code or claude.ai can connect to with OAuth.
- **Voice, accounts and an admin page.** Speech input and output in the browser, multi-user accounts with roles, and an admin page for tools and users.

## Quick start

You need Docker with Compose v2, a [Google API key](https://aistudio.google.com/app/apikey) and `openssl`.

```bash
git clone https://github.com/theD1360/sparky.git
cd sparky
cp .env.example .env
```

Edit `.env` and set `GOOGLE_API_KEY`, `POSTGRES_PASSWORD`, `JWT_SECRET_KEY` (`openssl rand -hex 32`) and the three `OMNIROUTE_*` values that `.env.example` explains. Compose refuses to start without the `OMNIROUTE_*` values.

```bash
cp agent/mcp.example.json agent/mcp.json     # web search, fetch, git and time tools
docker compose up -d
docker compose exec server sparky db migrate # once, and after pulling a new migration
```

Open [http://localhost:3000](http://localhost:3000), choose **Create an account**, and register. The first account becomes the administrator.

| Service | Address |
|---------|---------|
| Web UI | http://localhost:3000 |
| API, WebSocket and remote MCP | http://localhost:8000 |
| Health check | http://localhost:8000/health |
| OmniRoute dashboard (this machine only) | http://localhost:20128 |

The full guide, with troubleshooting, is on the [documentation site](https://thed1360.github.io/sparky/getting-started/quick-start/).

> **Security first.** Before anyone else can reach the server, set `JWT_SECRET_KEY`, close the PostgreSQL and Redis ports, and read [Production and hardening](https://thed1360.github.io/sparky/operations/hardening/). Registration is open, and the WebSocket still accepts a legacy connection that names a `user_id` without a token.

## How memory works

Sparky remembers in two tiers.

1. **During a chat**, each conversation is saved as a checkpoint in PostgreSQL. Before every turn Sparky adds a short block of context: its core directives, what it has learned about itself and about you, and knowledge relevant to your message.
2. **In the background**, about a minute after you stop typing (and after every third message), a worker reads the checkpoint and extracts facts, preferences, goals and decisions. It stores them as items and links in the knowledge graph, with embeddings for search.

The graph has three parts: shared knowledge with source links, a private area per user, and Sparky's own lessons. Something you state outright is used at once. Something Sparky only infers must be seen three times first. Everything is visible and deletable on the Brain page. Read more in [How Sparky remembers](https://thed1360.github.io/sparky/concepts/memory/).

## Documentation

Full documentation: **https://thed1360.github.io/sparky/**

| | |
|---|---|
| [Getting started](https://thed1360.github.io/sparky/getting-started/quick-start/) | Install, first account, choosing a model |
| [User guide](https://thed1360.github.io/sparky/user-guide/chat/) | Chat, approvals, research, Brain, scheduled tasks, connecting Claude |
| [Worked examples](https://thed1360.github.io/sparky/examples/) | Ten tasks, step by step |
| [Concepts](https://thed1360.github.io/sparky/concepts/architecture/) | Architecture, memory, safety, Deep Agents |
| [Operations](https://thed1360.github.io/sparky/operations/configuration/) | Configuration reference, Docker, backups, hardening |
| [Reference](https://thed1360.github.io/sparky/reference/cli/) | CLI, HTTP API, WebSocket, MCP server |

The documentation source is in [`docs/`](docs/).

## Development

Run the backend and web UI without Docker (PostgreSQL and Redis still run in Docker):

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

Details, including the settings to change for a non-Docker run, are in [Local development](https://thed1360.github.io/sparky/getting-started/local-development/). Conventions are in [Contributing](https://thed1360.github.io/sparky/development/contributing/). Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/).

```text
agent/        Python backend (FastAPI, Deep Agents, worker, CLI) and its tests
web_ui/       React web interface
docs/         Documentation source (MkDocs Material)
docker-compose.yml, Dockerfile, .env.example
```

## Testing

```bash
cd agent && poetry run pytest                              # backend
cd web_ui && CI=true npm test -- --watchAll=false          # frontend
```

Integration tests need a throwaway PostgreSQL with pgvector, set with `SPARKY_TEST_DB_URL`. See [Testing](https://thed1360.github.io/sparky/development/testing/).

## License

MIT. See [LICENSE](LICENSE).
