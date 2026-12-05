# Testing

This page explains how to run the backend and frontend tests, what the integration tests need, and what is and is not covered by continuous integration.

!!! note "What was run"
    The integration command with `SPARKY_TEST_DB_URL`, the entity integration tests (59 passed), the registry and approval-gate tests, a Jest file inside the `ui` container and ESLint were run for this page. The full suites were not, so a failing test may exist that this page does not mention.

## Backend (pytest)

Python 3.13 or newer and Poetry.

```bash
cd agent
poetry install
poetry run pytest
```

Configuration is in `agent/pytest.ini`: async tests run automatically (`asyncio_mode = auto`) and `pythonpath = . src`, so test files import modules from `agent/src` directly. Test folders under `agent/tests/` mirror the source areas: `cli`, `commands`, `database`, `events`, `knowledge_graph`, `middleware`, `prompts`, `scheduled_tasks`, `server` (including `server/mcp`), `services`, `sparky`, `task_queue` and `tool_chain`. Two folders keep old names (`badrobot`, `badmcp`). The `bot` folder holds an older test of the orchestrator. It patches `sparky.providers.gemini_provider`, a module that no longer exists, so it probably fails. Not run; do not rely on it.

Run part of the suite:

```bash
poetry run pytest tests/knowledge_graph -q
poetry run pytest tests/sparky/test_approval_gates_git_files.py
poetry run pytest -k "scheduled"
```

Development dependencies include `pytest-asyncio` and `fakeredis`, so most tests need no Redis.

### Integration tests

Tests marked `integration` need a real PostgreSQL with pgvector. They skip themselves unless `SPARKY_TEST_DB_URL` is set. They run the Alembic migrations on that database and **truncate `kg_nodes` and `kg_edges`**, so use a throwaway database, never `sparky_db`. The knowledge graph fixtures refuse a database whose name does not contain `test`, and always refuse `sparky_db`.

```bash
docker compose up -d postgres
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE sparky_test"'
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d sparky_test -c "CREATE EXTENSION IF NOT EXISTS vector"'
export SPARKY_TEST_DB_URL=postgresql://<user>:<password>@localhost:9433/sparky_test
cd agent
poetry run pytest tests/knowledge_graph tests/sparky/test_checkpoint_postgres.py
```

The tests assume the default embedding size of 768. With the Compose stack running, the user and password are the `POSTGRES_USER` and `POSTGRES_PASSWORD` of your `.env`. Drop the database when you are done (`DROP DATABASE sparky_test`). The suite signs tokens with a fixed test key, so no `JWT_SECRET_KEY` is needed. Tests that do not need PostgreSQL run with a plain `poetry run pytest`.

## Frontend (Jest)

Node.js 20 and npm.

```bash
cd web_ui
npm install
CI=true npm test -- --watchAll=false
```

The tests use React Testing Library and live next to the code as `*.test.js`. The Brain tests replace the three.js scene with a mock. There is no lint script. With the Compose stack running you can use the `ui` container instead of a local Node.js:

```bash
docker compose exec -T ui sh -c 'CI=true npm test -- --watchAll=false src/utils/chatUnread.test.js'
docker compose exec -T ui npx eslint src/utils/chatUnread.js
```

Plain `npx jest` does not work, because the project uses the `react-scripts` test runner. See [Web UI architecture](web-ui-architecture.md#commands).

## Documentation

```bash
python3 -m venv .venv-docs
.venv-docs/bin/pip install -r docs-requirements.txt
.venv-docs/bin/mkdocs build --strict
```

`--strict` turns warnings, such as a broken link, into errors. The same command runs in CI on every pull request that touches documentation.

## Commit checks

Commit messages follow [Conventional Commits](contributing.md#conventional-commits), checked by a Commitizen pre-commit hook:

```bash
pip install pre-commit commitizen
pre-commit install --hook-type commit-msg
```

## Continuous integration

Two workflows run on pull requests. `.github/workflows/ci.yml` runs the web UI checks (`npx eslint src` and the Jest suite) and the agent tests that need no database: `tests/knowledge_graph`, then `tests/sparky`, `tests/server`, `tests/scheduled_tasks`, `tests/commands`, `tests/events`, `tests/badmcp`, `tests/cli` and `tests/prompts`, with some tests left out until they are fixed (see the comments in the file). The integration tests that need PostgreSQL do not run there. `.github/workflows/docs.yml` builds and publishes this documentation. Run the integration tests locally before you open a pull request.
