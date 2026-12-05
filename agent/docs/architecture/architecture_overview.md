# Architecture overview

Components, with the code that implements them:

* **Chat server** (`src/servers/chat/`): FastAPI and WebSocket API used by the web UI. Hosts the `AgentOrchestrator` for interactive chats.
* **Agent orchestrator** (`src/sparky/agent_orchestrator.py`): runs one chat turn. It builds the per-turn context, calls the provider, stores `ChatMessage` rows for the UI history and may enqueue a background compile job. It also parses `/research <question>`.
* **Provider** (`src/sparky/providers/langchain_provider.py`): a Deep Agents / LangGraph graph over any LangChain chat model (`AGENT_MODEL`, `provider:model`). Conversation state is checkpointed in PostgreSQL per chat (`src/sparky/checkpointing.py`).
* **Context assembler** (`src/sparky/context_assembler.py`): core directives, per-user persona and relevant shared knowledge for each turn.
* **Knowledge graph** (`src/knowledge_graph/`): tables `kg_nodes` and `kg_edges` in two namespaces (shared `domain` knowledge and per-user `persona`), written only by the background compiler.
* **Operational graph** (`nodes` and `edges` tables, `src/database/repository.py`): chats, messages, users, tasks, files and workflows.
* **Worker** (`src/commands/worker.py`): consumes `RunAgentTask` and `CompileGraph` commands from the Redis command bus and runs scheduled tasks.
* **MCP tools** (`src/sparky/langchain_toolchain.py`, `src/tools/`): external tool servers, including the `knowledge` server (tasks, workflows), plus `git`, `fetch`, `time` and `duckduckgo`; the file tools and `execute` are Deep Agents built-ins (see [agent_runtime.md](../core/agent_runtime.md)).
* **PostgreSQL with pgvector and Redis 8**: storage and command bus (see `docker-compose.yml`).

## Data flow

1. A message arrives from the web UI, a client or a worker task run.
2. The orchestrator assembles the context block and runs the graph for the chat's thread; the checkpoint is updated.
3. Tool calls go through the middleware chain and MCP toolchain.
4. The response is returned and `ChatMessage` rows are saved for the UI.
5. When due (research turn, history compaction, or every `SPARKY_COMPILE_EVERY_TURNS` turns), a `CompileGraphCommand` is enqueued. The worker later turns the checkpoint into knowledge graph nodes and edges.

Details, storage layout, privacy model and failure behaviour: [two_tier_memory.md](two_tier_memory.md).
