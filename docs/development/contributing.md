# Contributing

This page gives the conventions for changing Sparky: branches, commits, tests, documentation and tooling.

## Workflow

1. Start from `main` on a new branch. Do not commit to `main` directly.
2. Make small, atomic commits with [Conventional Commits](#conventional-commits) messages.
3. Add or update tests for every feature, fix or behavior change, and run them: see [Testing](testing.md).
4. Update the documentation in the same change if behavior, settings or commands change.
5. Remove temporary and one-off files before you commit. Do not commit `.env`, `agent/mcp.json` or any secret.
6. Open a pull request against `main`.

For the contributor guide, code of conduct, security reporting and support, see [CONTRIBUTING.md](https://github.com/theD1360/sparky/blob/main/CONTRIBUTING.md), [CODE_OF_CONDUCT.md](https://github.com/theD1360/sparky/blob/main/CODE_OF_CONDUCT.md), [SECURITY.md](https://github.com/theD1360/sparky/blob/main/SECURITY.md) and [SUPPORT.md](https://github.com/theD1360/sparky/blob/main/SUPPORT.md) in the repository root.

## License

Sparky is under the [PolyForm Noncommercial License 1.0.0](https://github.com/theD1360/sparky/blob/main/LICENSE). Keep the `Required Notice:` line in `LICENSE` with any copy you share. Commercial use needs a separate license: see [COMMERCIAL.md](https://github.com/theD1360/sparky/blob/main/COMMERCIAL.md).

## Conventional Commits

Commit messages use this format:

```text
<type>[optional scope]: <description>

[optional body]

[optional footer(s)]
```

Types:

| Type | Use for |
|------|---------|
| `feat` | A new feature |
| `fix` | A bug fix |
| `docs` | Documentation only |
| `style` | Formatting that does not change meaning |
| `refactor` | A change that neither fixes a bug nor adds a feature |
| `perf` | A performance improvement |
| `test` | Adding or correcting tests |
| `build` | Build system or dependency changes |
| `ci` | CI configuration |

Example: `feat(brain): live map updates`. A Commitizen pre-commit hook checks the message (`pre-commit install --hook-type commit-msg`). `.cz.yaml` configures it.

## Code style

The backend uses `black` (line length 88), `isort` (profile `black`) and `pylint` (`.pylintrc`). They are declared in `agent/pyproject.toml`. The project does not use ruff. The frontend relies on the ESLint rules built into Create React App.

```bash
cd agent
poetry run black src tests
poetry run isort src tests
```

## Where documentation goes

All documentation is in `docs/` and is published with MkDocs Material. Pages live in the section that matches their reader:

| Folder | For |
|--------|-----|
| `docs/getting-started/` | First-time setup |
| `docs/user-guide/` | Using the web UI |
| `docs/concepts/` | How the system works |
| `docs/operations/` | Running and securing a deployment |
| `docs/reference/` | Exact lists: CLI, API, settings, protocol |
| `docs/development/` | Working on the code |
| `docs/examples/` | Worked examples |

Rules for writing:

- Start each page with one sentence that says what it covers.
- Use second person in guides, short sentences, and sentence-case headings.
- Put every command in a fenced code block.
- Use the names in the [glossary](../glossary.md): "Brain", "persona", "worker".
- Verify defaults, variable names and routes in the code. The code wins over a document.
- Write relative links to `.md` files. The build fails on a broken link.

To preview and check the documentation locally, follow [Testing: Documentation](testing.md#documentation). `mkdocs serve` serves the site at `http://127.0.0.1:8000`.

Some code and tests point at old documentation paths. `agent/docs/knowledge_graph/knowledge_graph.md` is a symbolic link to `docs/concepts/knowledge-graph.md`, because a test reads the generated type tables from that path. A few other files under `agent/docs/` and `web_ui/docs/` are one-line pointers to the new pages. Do not delete them without updating the code comments that name them.

When you change `agent/src/knowledge_graph/kg_types.py`, the tables between the `kg-registry` markers in `docs/concepts/knowledge-graph.md` must match `render_docs_tables()`. A test checks this.
