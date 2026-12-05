# Contributing to Sparky

Thanks for helping. Sparky is maintained by one person, so small, focused pull requests that are easy to review get merged fastest. Please read the [Code of Conduct](CODE_OF_CONDUCT.md) first.

For questions, use [Discussions](https://github.com/theD1360/sparky/discussions) (see [SUPPORT.md](SUPPORT.md)). For security problems, follow [SECURITY.md](SECURITY.md), not a public issue. For an idea larger than a bug fix, open an issue before you write code.

## Licence of your contribution

Sparky is released under the [PolyForm Noncommercial License 1.0.0](LICENSE). The copyright holder, Diego Alejos, reserves all commercial rights (see [COMMERCIAL.md](COMMERCIAL.md)). That only works if the holder can use contributions commercially, so contributions need an inbound grant.

By submitting a contribution (a pull request, patch or other change), you agree that:

1. **Project licence.** You license the contribution to the project and its users under the project's licence, the PolyForm Noncommercial License 1.0.0.
2. **Commercial rights.** You also grant the copyright holder a perpetual, worldwide, non-exclusive, irrevocable, royalty-free right to use, reproduce, modify, distribute, sublicense, relicense and commercialise the contribution, in whole or in part, under any terms, including commercial and proprietary ones. You keep your own copyright in what you wrote.
3. **Right to submit.** You wrote the contribution, or you otherwise have the right to submit it under these terms, and nothing in it comes from a source whose licence would conflict (for example code copied from a project under an incompatible licence). Your employer, if any, does not claim rights in it, or has agreed to this grant.
4. **Sign-off.** You certify this by adding a `Signed-off-by: Your Name <you@example.com>` line to every commit, which `git commit -s` does for you. A pull request with unsigned commits will be asked to fix them (`git rebase --signoff main`, then force-push your branch). The email can be your GitHub `noreply` address.

This is a plain-language summary modelled on the Developer Certificate of Origin and common contributor agreements. It is not legal advice, and the maintainer may adjust these terms for future contributions.

## Set up

Prerequisites: Docker with Compose, and a Google API key (or an OmniRoute key). Details are in [README.md](README.md) and [DOCKER_SETUP.md](DOCKER_SETUP.md).

```bash
cp .env.example .env     # fill in keys; set JWT_SECRET_KEY and POSTGRES_PASSWORD
docker compose up -d     # ui, server, worker, omniroute, redis, postgres (pgvector)
docker compose exec server sparky db migrate
```

The UI is at <http://localhost:3000> and the API at <http://localhost:8000>. The `sparky` CLI (`agent/src/cli`) runs inside the `server` container (`docker compose exec server sparky --help`); locally you can run `poetry install` in `agent/`, then `poetry run sparky ...`. The repository is mounted into the containers, so edits to `agent/src` and `web_ui/src` show up without a rebuild (restart `server` and `worker` for backend changes).

### Backend tests

Backend tests are pytest, run from `agent/` (`agent/pytest.ini`). Most tests need no services. Integration tests (marker `integration`, mainly `agent/tests/knowledge_graph/` and parts of `agent/tests/database/`) need a real Postgres with pgvector and are skipped unless `SPARKY_TEST_DB_URL` is set. The database name must contain `test`; the tests refuse to run against `sparky_db`.

```bash
# one-time: create a throwaway database on the compose Postgres
docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE DATABASE sparky_kg_test"

# run tests (the URL uses the in-network host name `postgres`)
docker compose exec -T \
  -e SPARKY_TEST_DB_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/sparky_kg_test" \
  server pytest tests/knowledge_graph -q
```

Run the paths you touched rather than everything. Without a database: `docker compose exec -T server pytest tests/sparky -q`. `.env.example` shows the default `POSTGRES_USER` and `POSTGRES_DB`; export your `.env` values in your shell (or substitute them) before running the commands above.

Running several test directories in one pytest invocation can fail at collection because of duplicate test module names. If that happens, run them as separate invocations (CI does this).

### Web UI checks

```bash
docker compose exec -T ui npx eslint src
docker compose exec -T ui env CI=true npx react-scripts test --watchAll=false
```

ESLint uses the `react-app` config from `web_ui/package.json`. UI tests are React Testing Library tests under `web_ui/src`.

## Known failing tests

Some legacy tests fail on `main` (stale mocks in `agent/tests/database`, `task_queue`, `badrobot`, `bot`, `middleware`, `services` and `tool_chain/test_prompt_caching.py`). When last measured, a full run against a test database gave roughly 55 failed and 59 errors out of about 1,500 tests. Do not fix unrelated ones in a feature PR, and do not add new ones: compare the failing set before and after your change (`pytest -q 2>&1 | grep -E '^(FAILED|ERROR)' | sort`) and say in your PR that it is unchanged. Fixes for the legacy failures are welcome as their own PR.

## Branches, commits and pull requests

- Branch from `main`, with one branch and one PR per feature or fix. Branch names follow the commit type: `feat/chat-unread`, `fix/jwt-secret`, `chore/license-noncommercial`.
- Commit messages use [Conventional Commits](https://www.conventionalcommits.org/) with an optional scope: `feat(kg): ...`, `fix(chat-ui): ...`, `fix(security): ...`, `docs: ...`, `chore: ...`, `refactor(mcp): ...`. Commitizen is configured (`.cz.yaml`, `.pre-commit-config.yaml`); `pre-commit install --hook-type commit-msg` enforces the format locally.
- Explain the why in the commit body, and sign off (`git commit -s`).
- PRs are merged with a merge commit, so keep your branch history readable.
- Keep PRs focused. Put refactors and drive-by cleanups in separate PRs.

A good PR contains:

- A short summary of what changed and why, and how you tested it.
- Tests for new behaviour and for bugs you fix (a failing test first is ideal).
- Docs updates when behaviour or configuration changes: `agent/docs/` for the backend, `web_ui/docs/` for the UI, `.env.example` for new settings.
- Screenshots or a short recording for any UI change, in light and dark mode where relevant.

## Code style

- **Python** (3.13): [black](https://black.readthedocs.io/) (line length 88) and [isort](https://pycqa.github.io/isort/) (`profile = "black"`), configured in `agent/pyproject.toml`; pylint is configured in `.pylintrc`. Format only the files you change (`black path/to/file.py`). The code base is not fully formatted yet, so do not reformat whole directories.
- **JavaScript** (React, Material UI): ESLint `react-app`. Follow the design rules in [`web_ui/docs/DESIGN_SYSTEM.md`](web_ui/docs/DESIGN_SYSTEM.md): tokens come from `web_ui/src/styles/tokens.js`, one accent colour, sentence case, no gradients or shadows on flat surfaces.
- Architecture notes live in `agent/docs/` (start with `agent/docs/architecture/architecture_overview.md`) and `web_ui/docs/ARCHITECTURE.md`.

## Security-sensitive areas

Take extra care, add tests, and flag these in your PR description. Changes here get a closer review.

- **Approval gates** in `agent/src/sparky/agent_runtime.py`: shell commands, mutating `git_*` tools and writes to `SENSITIVE_WRITE_PATHS` need user approval. Never weaken or bypass them. Tests: `agent/tests/sparky/test_approval_gates*.py`.
- **Outbound URL guard** for user- and admin-supplied MCP server URLs: `agent/src/services/url_guard.py` and `agent/src/servers/chat/mcp/`.
- **Memory privacy scoping**: knowledge-graph reads and writes are scoped per user and persona (see "Privacy model" in `agent/docs/architecture/two_tier_memory.md`). Private memory must never leak across users.
- **Authentication and ownership checks** on routes (JWT handling, chat and file ownership), and database migrations (`agent/src/database/migrations`).

Never commit secrets, `.env` files, or private memory content, including in tests and fixtures.
