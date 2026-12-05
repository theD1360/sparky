# Architecture overview

This page describes the parts of Sparky, what each one does, where its code lives, and how a message travels through them.

```mermaid
flowchart LR
    Browser["Web UI<br/>(React)"] -->|"REST + WebSocket"| Server
    MCPClient["MCP client<br/>(Claude Code, claude.ai)"] -->|"OAuth + /mcp"| Server
    subgraph Server["Chat server (FastAPI)"]
        Orchestrator["Agent orchestrator"] --> Provider["Provider<br/>(Deep Agents graph)"]
        Orchestrator --> Assembler["Context assembler"]
    end
    Provider -->|tools| MCPServers["MCP servers<br/>(git, fetch, time, search, knowledge)"]
    Provider -->|"LLM calls"| Model["Chat model<br/>(Gemini, OmniRoute, ...)"]
    Provider <-->|checkpoints| PG[("PostgreSQL + pgvector")]
    Assembler --> PG
    Assembler --> Redis[("Redis")]
    Orchestrator -->|"compile job"| Redis
    Redis -->|commands| Worker["Worker"]
    Worker --> PG
    Worker -->|"events"| Redis
    Redis -->|"live updates"| Server
```

## Components

| Component | Code | What it does |
|-----------|------|--------------|
| **Chat server** | `agent/src/servers/chat/` | FastAPI app. REST routes, the WebSocket `/ws/chat`, the remote MCP server and OAuth, and (when built) the web UI. |
| **Agent orchestrator** | `agent/src/sparky/agent_orchestrator.py` | Runs one chat turn: detects `/research`, runs the message middleware, builds the context, calls the provider, saves messages for the chat history, and queues a compile job when one is due. |
| **Provider** | `agent/src/sparky/providers/langchain_provider.py` | Builds the Deep Agents graph over any LangChain chat model (`AGENT_MODEL`). Conversation state is checkpointed in PostgreSQL per chat. See [Deep Agents: stock and custom](deep-agents.md). |
| **Context assembler** | `agent/src/sparky/context_assembler.py` | Builds the block of text added to every turn: directives, self-model, persona, past chats and relevant knowledge. |
| **Knowledge graph** | `agent/src/knowledge_graph/` | The tables `kg_nodes` and `kg_edges` in three namespaces (`domain`, `persona`, `self`), plus the compiler, the store, the Brain API and the memory tools. See [The knowledge graph](knowledge-graph.md). |
| **Operational graph** | `agent/src/database/repository.py` | The tables `nodes` and `edges`: chats, messages, users, tasks, files and workflows. |
| **Worker** | `agent/src/commands/worker.py` | Consumes commands from the Redis stream: compile jobs, agent tasks and scheduled task runs. See [Background worker](background-worker.md). |
| **MCP toolchain** | `agent/src/sparky/langchain_toolchain.py` | Loads external tool servers per user and exposes their tools, prompts and resources. See [MCP servers and tool loading](../operations/mcp-servers.md). |
| **Web UI** | `web_ui/` | React single-page app: chat, Brain, Tasks, Settings, Admin. See [Web UI architecture](../development/web-ui-architecture.md). |
| **PostgreSQL with pgvector, Redis 8** | `docker-compose.yml` | Storage, command bus, caches and live event fan-out. |

## One turn, step by step

1. A message arrives from the web UI over the WebSocket, from an MCP client, or from a worker task or scheduled run.
2. The orchestrator checks for `/research`, then runs the message through the middleware: file attachments, `@` resources and `/` commands. See [Message middleware](message-middleware.md).
3. The context assembler builds the context block. It never fails the turn; a part that times out is left out.
4. The Deep Agents graph runs on the chat's checkpoint. It may call tools, plan, and hand work to sub-agents. Gated actions pause for [approval](safety.md).
5. The reply is streamed back as WebSocket frames (thoughts, tool calls, results, the final message). Messages are saved for the chat history.
6. When due (a research turn, a summarized history, every third turn, or a quiet chat), a compile job goes to Redis. The worker later reads the checkpoint and writes the knowledge graph, then tells open browser tabs that something changed.

Details, storage layout, privacy and failure behaviour: [How Sparky remembers](memory.md).

## Design rules worth knowing

- **Foreground and background are separate.** The chat server answers users and does not extract knowledge. The worker extracts knowledge and does not answer users.
- **The context block is never stored.** It is added to each model call and is not written to the checkpoint, so it is not replayed or summarized.
- **Shared and private knowledge are kept apart in the database,** by namespace and `user_id`, and enforced in every read path.
- **Unattended runs are weaker than chats.** They have no shell, no approvals and no persona.
