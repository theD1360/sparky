# Sparky backend

This folder holds the Sparky backend: a FastAPI chat server, a background worker, the `sparky` command line tool and their tests. The package root is `src/` (run Python with `PYTHONPATH=agent/src`).

```bash
cd agent
poetry install                      # Python 3.13 or newer
poetry run sparky db migrate        # needs SPARKY_DB_URL (PostgreSQL with pgvector)
poetry run sparky chat start        # API on 127.0.0.1:8000
poetry run sparky agent worker      # background worker, needs Redis
poetry run pytest                   # tests
```

For the quick start with Docker, configuration, architecture and the CLI, read the documentation: <https://thed1360.github.io/sparky/>. The source of the documentation is in [`../docs`](../docs).

Useful pages:

- [Local development](../docs/getting-started/local-development.md)
- [Code map](../docs/development/code-map.md)
- [Configuration reference](../docs/operations/configuration.md)
- [CLI reference](../docs/reference/cli.md)
- [Testing](../docs/development/testing.md)

The files in `docs/` here are one-line pointers to the new pages, kept because code comments and one test refer to them.

Licensed under the MIT License, see [`../LICENSE`](../LICENSE).
