# Task Server / Agent Worker

## Overview

Background agent tasks are executed by a **dedicated worker process** via a Redis-backed command bus (`deegzlibs-command-bus`). Knowledge-graph `Task` nodes remain the durable ledger; Redis only transports `RunAgentTask` wakeups. The same worker also runs `CompileGraph` commands, which turn a chat checkpoint into knowledge graph nodes and edges.

## Running

```bash
# Docker Compose (recommended)
docker compose up worker

# Or locally (requires Redis + SPARKY_DB_URL)
export REDIS_URL=redis://localhost:6379/0
sparky agent worker
# equivalent: python -m commands.worker
```

Chat server still hosts the WebSocket API and relays worker events from `REDIS_EVENTS_CHANNEL` to connected clients.

## Architecture

1. Producers (CLI) call `enqueue_agent_task` → persist pending Task → `dispatch_async(RunAgentTaskCommand)`.
2. Worker reads the Redis Stream via a consumer group (`XREADGROUP`, reclaiming stale entries with `XAUTOCLAIM`), acks on completion, claims the Task (`pending` → `in_progress`), runs `AgentTaskExecutor`.
3. Progress events publish to Redis pub/sub; chat server forwards to WebSockets.
4. The chat server (or a worker task run) enqueues `CompileGraphCommand(thread_id, checkpoint_id, mode, user_id)` after a turn when a compile is due (research turn, history compaction, or every `SPARKY_COMPILE_EVERY_TURNS` turns). `CompileGraphHandler` runs `GraphCompiler.compile`, never raises and returns a `compiled`, `skipped` or `failed` status. The worker acknowledges every command whether or not it succeeded, so failed compile jobs are not retried. Details: [two_tier_memory.md](../architecture/two_tier_memory.md).
5. Worker also sweeps due user scheduled tasks (see `docs/core/scheduled_tasks.md`) and periodically reconciles stuck pending Tasks.

## Key modules

| Module | Role |
|--------|------|
| `commands/` | Bus DTOs, dispatch, worker loop, handlers |
| `commands/handlers/compile_graph.py` | `CompileGraph` handler (checkpoint to knowledge graph) |
| `knowledge_graph/` | Schema, store and compiler used by that handler |
| `services/agent_task_executor.py` | Bot execution for a claimed task |
| `sparky/task_queue.py` | KG Task CRUD + `claim_task` |
| `servers/chat/task_events_subscriber.py` | Redis → WebSocket fan-out |

## Deprecated

`AgentLoop` / `SPARKY_ENABLE_AGENT_LOOP` (in-process poll inside chat) is retired. Use the worker service instead.
