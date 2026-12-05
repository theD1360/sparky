# Background worker and command bus

This page explains the worker process: what it runs, how work reaches it through Redis, how agent tasks are stored, and how to run and scale it.

## What the worker does

The worker is a separate process from the chat server (`agent/src/commands/worker.py`). It reads commands from a Redis stream and runs:

| Work | Command | Source |
|------|---------|--------|
| Turn a chat into knowledge | `CompileGraphCommand` | Queued by the chat server after a turn, see [How Sparky remembers](memory.md#triggers) |
| Run a scheduled task | `RunScheduledTaskCommand` | Queued by the worker's own sweep, see [Scheduled tasks API](../reference/scheduled-tasks-api.md) |
| Run an agent task | `RunAgentTaskCommand` | Queued by `sparky agent tasks add`, see below |

The worker also runs three periodic jobs: the scheduled-task sweep (every `SPARKY_SCHED_SWEEP_SECONDS`, 15), the idle-chat sweep that queues compiles for chats that went quiet (every `SPARKY_COMPILE_IDLE_SWEEP_SECONDS`, 15), and the reconcile pass that re-dispatches stuck pending agent tasks (every `SPARKY_RECONCILE_INTERVAL_SECONDS`, 60).

Without a worker the chat still works. Nothing is learned, scheduled tasks never run, and queued work waits in Redis until a worker starts.

## Run it

```bash
# Docker Compose
docker compose up -d worker

# Without Docker (needs Redis and SPARKY_DB_URL)
sparky agent worker             # or: python -m commands.worker -n 1
```

`sparky agent worker` options: `--workers/-n` (process count, default `WORKER_PROCESSES`, 1), `--queue-name`, `--redis-url`, and `--no-scheduled-tasks` to switch off the scheduled-task sweep in that worker. To add capacity, raise `WORKER_PROCESSES` or run more worker containers. Several workers never run one scheduled task twice.

## How commands travel

1. A producer persists what it needs (for an agent task, a `Task` item in the database) and sends a command to the Redis stream `REDIS_QUEUE_NAME` (`sparky:commands`) through the `deegzlibs-command-bus` library.
2. The worker reads the stream as part of a consumer group, handles the command, and acknowledges it. A command that nobody acknowledged within `REDIS_COMMAND_BUS_VISIBILITY_TIMEOUT_SECONDS` (900) can be claimed by another worker.
3. The worker acknowledges every command whether it succeeded or not, so a failed command is not retried by the bus. Compile jobs and scheduled runs have their own retry rules.
4. Progress and results reach open browsers through Redis pub/sub (`REDIS_EVENTS_CHANNEL`, `REDIS_RESOURCE_EVENTS_CHANNEL`), and the chat server forwards them over WebSockets.

While a compile runs, that worker process does not read its next command. Scheduled runs are started as background tasks so they do not block the loop.

## Agent tasks

An agent task is an instruction that the worker runs once, in the background. Tasks are `Task` items in the database, so they survive restarts. Redis only wakes the worker.

```bash
sparky agent tasks add "Review the open TODOs in the repository" --metadata priority=high
sparky agent tasks list --status pending
sparky agent tasks get <task-id>
```

With `--chat <chat-id>` the task runs inside an existing chat and its output appears there. The statuses are `pending`, `in_progress`, `completed` and `failed`. Agent tasks run unattended, like scheduled tasks: nobody can approve an action, so approval requests are rejected. For users, [scheduled tasks](../user-guide/scheduled-tasks.md) are the supported way to run things later. The full command list is in the [CLI reference](../reference/cli.md#sparky-agent).

The queue lives in `agent/src/sparky/task_queue.py`. A worker claims a task with a compare-and-set from `pending` to `in_progress`, so two workers never run the same task.

## Key modules

| Module | Role |
|--------|------|
| `commands/` | Command classes, dispatch, the worker loop and handlers |
| `commands/handlers/compile_graph.py` | Compile handler: checkpoint to knowledge graph |
| `commands/handlers/run_scheduled_task.py` | Scheduled run handler |
| `commands/idle_compile.py` | Idle-chat sweep |
| `commands/scheduled_sweep.py` | Scheduled-task sweep |
| `knowledge_graph/` | Schema, store and compiler |
| `services/agent_task_executor.py` | Runs a claimed agent task |
| `servers/chat/task_events_subscriber.py` | Redis to WebSocket fan-out |

## Retired

The in-process agent loop (`AgentLoop`, `SPARKY_ENABLE_AGENT_LOOP`) is gone. The worker is the only runner of background work.
