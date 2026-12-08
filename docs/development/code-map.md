# Code map

This page maps the repository: where each part of Sparky lives and what to read first for common changes.

```text
sparky/
├── agent/                 Python backend (package root is agent/src)
│   ├── src/               Source (importable with PYTHONPATH=agent/src)
│   ├── tests/             pytest suite
│   ├── prompts/           LLM prompt files (identity, research, compiler prompts)
│   ├── skills/            Built-in skills (one folder each, with a SKILL.md)
│   ├── scripts/           init-sparky-db.sql and one-off maintenance scripts
│   ├── mcp.example.json   Template for agent/mcp.json
│   └── pyproject.toml     Dependencies and tool settings (Poetry)
├── web_ui/                React app (Create React App)
├── docs/                  This documentation (MkDocs)
├── docker-compose.yml     Development stack
├── Dockerfile             Backend image
├── Makefile               build-ui, deploy-ui, clean
└── .env.example           Environment template
```

## Backend, `agent/src`

| Folder | What is in it |
|--------|---------------|
| `servers/chat/` | The FastAPI app. `chat_server.py` holds the app, the WebSocket endpoint, file upload, and the `ConnectionManager`. `turns.py` is the `TurnRunner` (detached turns, stop, approvals). `routes/` has one module per area (auth, chats, user, admin, user_management, brain, self_model, scheduled_tasks, oauth_apps, models, prompts, resources, health, documents, attachments, skills). `mcp/` is the remote MCP server and OAuth. |
| `sparky/` | The agent. `agent_orchestrator.py` (a turn), `providers/langchain_provider.py` (the Deep Agents graph and the `researcher` and `general-purpose` sub-agent specs; which tools each gets is in `_resolve_subagents`), `agent_runtime.py` (backend, permissions, approvals, call limits), `context_assembler.py`, `checkpointing.py`, `chat_models.py`, `langchain_toolchain.py` and `mcp_toolkit.py` (MCP tools), `middleware/` (message middleware), `task_queue.py`, `turn_notes.py`. |
| `knowledge_graph/` | The memory system: `compiler.py`, `store.py`, `schema.py`, `kg_types.py` (the type registry), `recall.py` (the agent's memory tools), `self_model.py`, `relevance.py`, `brain.py`, `retention.py`, `backfill.py`, `maintenance.py`. Documents: `documents.py` (parse, chunk, ingest, search), `document_files.py` (originals on disk), `attachments.py` (chat attachments), `document_catalog.py` (the names-only catalog in every turn's context, cached per user and retired by the store on any document change) and `document_tools.py` (the `list_documents`, `get_document` and `delete_document` tools and the delete approval card text). Plans: `plans.py` (the `save_plan` and `update_plan_text` fields, plan state and versions in provenance, status changes, matching `write_todos` to steps) and `plan_log.py` (the run log behind `note_plan_step`, and the active-plan lines of the per-turn context). |
| `commands/` | The command bus and the worker: `worker.py`, `commands.py`, `handlers/`, `idle_compile.py`, `scheduled_sweep.py`, `reconcile.py`, `enqueue.py`. |
| `services/` | Business logic: auth, users, chats, files, messages, model catalog, scheduling (`schedule_math.py`, `scheduled_task_service.py`, `schedule_tools.py`), `url_guard.py`, `user_mcp.py`. |
| `database/` | SQLAlchemy models (`models.py`, `kg_models.py`, `auth_models.py`, `oauth_models.py`), `repository.py`, `embeddings.py`, and `migrations/versions/` (Alembic). |
| `models/` | Pydantic models for the WebSocket (`websocket.py`, `enums.py`). |
| `events/` | The internal event bus and resource events. |
| `middleware/` | `auth_middleware.py`: JWT dependencies and `require_admin`. |
| `cli/` | The `sparky` command (Typer). |
| `client/` | The terminal client. |
| `tools/knowledge/` | The `knowledge` MCP server (workflows and prompts). |
| `badmcp/` | MCP configuration loading (`config.py`, `mcp_json.py`). The name is historical. |
| `utils/` | Small helpers. |

The type registry in `knowledge_graph/kg_types.py` is the one place that defines node types and relations. A test keeps the tables in [The knowledge graph](../concepts/knowledge-graph.md) in sync with it.

## Where to start

| To change | Start in |
|-----------|----------|
| What the agent is told | `agent/prompts/identity_prompt.md`, `context_assembler.py` |
| What needs approval or is blocked | `sparky/agent_runtime.py` (`SENSITIVE_WRITE_PATHS`, `build_permissions`) |
| How a chat turn runs | `sparky/agent_orchestrator.py`, `servers/chat/turns.py` |
| What Sparky learns | `knowledge_graph/compiler.py`, the extraction prompt, `kg_types.py` |
| Plans | `knowledge_graph/plans.py`, `servers/chat/routes/plans.py`, `sparky/plan_commands.py` (`/make-plan`, `/execute-plan`), `sparky/plan_sync.py` (todos to plan); the web UI has `components/chat/PlanCard.js`, `components/planning/` (`PlanPanel.js`, `PlanEditor.js`, `PlanCompare.js`, `PlanVersions.js`) and the Plan tab of `DocumentViewer.js`; scheduled runs of a plan are `/execute-plan` in a task prompt (`commands/handlers/run_scheduled_task.py` runs it like any prompt) |
| Uploaded documents and search | `knowledge_graph/documents.py`, `servers/chat/routes/documents.py`; the pages are `web_ui/src/pages/Documents.js` and `DocumentViewer.js` |
| Skills (Agent Skills) | `sparky/skills/` (`spec.py` parses and validates, `store.py` is the SQL, `service.py` lists and decides what each user sees and writes server skills, `remote.py` imports from a URL through the URL guard, `drafts.py` is the `draft_skill` tool, `backends.py` and `wiring.py` plug them into Deep Agents; `SKILLS_SCOPE` carries the owner of a scheduled run), `servers/chat/routes/skills.py`, the skills section at the end of `servers/chat/routes/admin.py`, migration `026_server_settings.py`, the built-in skills in `agent/skills/`; the slash pin is in `sparky/middleware/message_middlewares.py`; the pages are `web_ui/src/components/settings/SkillsPane.js`, `AddSkillDialog.js`, `UpdateSkillDialog.js` and `web_ui/src/components/admin/AdminSkillsPane.js` |
| An API route | `servers/chat/routes/<area>.py`, then register it in `chat_server.py` |
| A remote MCP tool | `servers/chat/mcp/tools_<area>.py`, see [Remote MCP server](../reference/mcp-server.md#adding-a-tool) |
| A CLI command | `cli/<group>.py`, register in `cli/__init__.py` |
| The database schema | a new file in `database/migrations/versions/` (`sparky db create`) |
| A background job | `commands/` |

## Frontend

See [Web UI architecture](web-ui-architecture.md).

## Naming leftovers

The project used to be called BadRobot. You will still see `badmcp`, `tests/badrobot`, the `metamcp_*` default database names and `badrobot_ui_node_modules` in comments. They are harmless historical names.
