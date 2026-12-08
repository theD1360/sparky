# Scheduled tasks API

This page is the reference for scheduled tasks: the data model, how the scheduler runs them, the safety rules, the HTTP routes and the settings.

For the user view see [Scheduled tasks](../user-guide/scheduled-tasks.md).

A user can ask the agent to do something later or repeatedly ("every weekday at 9, summarize
my unread news"). Each task is stored per user, fired by the worker, and run unattended **as
its owner**. The result of every run is a normal chat in the owner's list.

This replaces the old global `scheduled_tasks.yaml` scheduler, which is gone (along with
`sparky agent schedule ...`, the worker's 10-second tick and the global `add_task` /
`list_tasks` / ... MCP tools of the `knowledge` server). The knowledge-graph `Task` queue
(`sparky agent tasks ...`, `RunAgentTaskCommand`) is unchanged.

## Model

Tables (migrations `012_scheduled_tasks.py`, `013_scheduled_run_dispatch.py`):

* `scheduled_tasks`: `id`, `user_id`, `name`, `prompt`, `schedule_kind` (`cron` | `once` |
  `interval`), `cron_expr`, `run_at`, `interval_seconds`, `timezone` (IANA), `enabled`,
  `model` (null = default model), `chat_mode` (`fresh` | `continue`), `continue_chat_id`,
  `next_run_at`, `last_run_at`, `last_status`, `consecutive_failures`, timestamps. Partial
  index on `next_run_at WHERE enabled`.
* `scheduled_task_runs`: `id`, `task_id` (cascade delete), `user_id`, `scheduled_for`,
  `started_at`, `finished_at`, `status` (`queued` | `running` | `succeeded` | `failed` |
  `timed_out` | `skipped`), `chat_id`, `error` (max 2000 chars), `trigger` (`scheduled` |
  `manual` | `mcp` | `agent`), `attempt`, `not_before` (retry back-off), `last_dispatched_at` (when the sweep last re-sent
  the run to a worker), `created_at`. The
  run rows are the audit trail of unattended runs.

Schedules (`services/schedule_math.py`), always evaluated in the task's time zone:

* `cron`: standard **5-field** expression only (no seconds, no `@daily`).
* `once`: one `run_at`; after it fires the task is disabled with `next_run_at = null`.
* `interval`: every `interval_seconds`, anchored to the previous scheduled time (no drift).
* Daylight saving: a wall time that does not exist (spring-forward gap) runs shifted
  forward by the gap (02:30 becomes 03:30); a wall time that exists twice (fall-back) runs
  once, at its first occurrence. Fires are strictly increasing.
* Limits: runs must be at least `SPARKY_SCHED_MIN_INTERVAL_SECONDS` apart (checked on the
  next 5 fires of a cron), 25 tasks per user, prompt at most 8000 characters, name at most
  120, `interval_seconds` at most 366 days (HTTP `400` beyond that). A `once` time must be in
  the future when it is set or changed (an unchanged schedule is not re-validated, so a
  finished one-time task can still be renamed).

## Execution

1. **Sweep** (`commands/scheduled_sweep.py`): every worker runs it every
   `SPARKY_SCHED_SWEEP_SECONDS`. `claim_due` selects due tasks `FOR UPDATE SKIP LOCKED`,
   moves `next_run_at` to the first fire after now and inserts a `queued` run, all in one
   transaction, so several workers never run a task twice. It then dispatches
   `RunScheduledTaskCommand(run_id)`. A task that is due while one of its runs is still
   `queued` or `running` gets a `skipped` run (`previous run still active`) instead of a
   second run. The sweep also re-dispatches runs queued for over 2 minutes (lost message,
   busy user, retry back-off elapsed, worker at its concurrency bound); each re-dispatch is
   claimed with an `UPDATE` of `last_dispatched_at`, so across all workers a run is
   re-sent at most once per 120 s. It fails runs a dead worker left `running`
   (over twice the timeout) and prunes runs older than `SPARKY_SCHED_RETENTION_DAYS`.
2. **Missed runs**: `next_run_at` is recomputed from *now*, so any number of missed fires
   gives one catch-up run. A run more than `SPARKY_SCHED_MISSED_GRACE` seconds late is
   recorded as `skipped` and not run.
3. **Handler** (`commands/handlers/run_scheduled_task.py`): idempotent (a redelivered
   message finds the run no longer `queued`). The handler only *starts* the run as a tracked
   background asyncio task (at most `SPARKY_SCHED_MAX_CONCURRENT` per worker, default 2; over
   the bound the run stays `queued` for the sweep), so a run of up to 15 minutes never blocks
   the worker loop, the sweep or other commands. On worker shutdown the in-flight tasks are
   cancelled and awaited (a cancelled run is recorded `failed`); exceptions are logged. A task
   or run deleted mid-run ends as a clean no-op. One running run per user at a time (a second
   stays `queued` until the first ends). Refuses when the owner's account is disabled or
   deleted. Creates the chat, stamps it, runs the prompt with
   `asyncio.wait_for(SPARKY_SCHED_RUN_TIMEOUT)` (`timed_out`), records the result.
4. **Failure handling**: infrastructure errors (network, provider overload, database blips)
   get one retry after 5 minutes: the SAME run goes back to `queued` with `attempt = 2` (its
   `error` says why attempt 1 failed, its chat is reused), so a run only reaches a final
   status (`succeeded` / `failed` / `timed_out`) after the last attempt, which is what the
   UI toasts and sidebar dot follow. A retried failure is not counted toward auto-pause.
   `finish_run` only updates a run that is still `running`, so a reaped run is not
   overwritten by a late result. After 5 consecutive failures (`failed` or `timed_out`) the task is
   paused (`enabled = false`); resuming resets the streak.
5. **Chats**: `fresh` (default) creates a chat per run named `"<task name> · <date>"`;
   `continue` keeps writing to one chat (`continue_chat_id`, the live thread; if the user
   deleted it a new one is created). Every run chat is stamped with
   `{task_id, run_id}`; `GET /api/user/{user_id}/chats` returns it per chat as
   `scheduled_task` (`null` for ordinary chats).

## Running a plan

A task whose prompt is `/execute-plan <plan id or name>` runs one of the owner's [plans](../user-guide/plans.md). There is no extra field: the built-in command is handled by `CommandPromptMiddleware` (`sparky/plan_commands.py`) inside the run, like in a chat, with these rules for an unattended run (`autonomous`):

* Only an **approved** (or in-progress) plan runs. A draft, an abandoned or an unknown plan produces a one-sentence reply in the run's chat and no run of the plan; the task run itself still succeeds. A proposed edit waiting on the plan is ignored: the approved version runs. The plan id of the first version names the plan for good (`plan_id`), so the task follows edits.
* A finished plan starts over (every step pending again, the finish time cleared), so a recurring task runs the whole plan each time.
* A plan another chat is running right now is not taken over, unless that chat was itself an unattended run that did not finish. The run's chat is recorded in the plan's `chats` with `unattended: true` and `note: "scheduled run"`.
* Progress is written from the run's `write_todos` calls to the plan of the task's owner only. An autonomous run has no memory user (`CURRENT_USER_ID` stays unset); the owner id is carried in a separate ContextVar, `CURRENT_PLAN_USER` (`knowledge_graph/plans.py`), that the plan sync reads and nothing else does.
* All the rules below apply: no shell, approvals rejected, no scheduling tools. The plan tools `save_plan` and `update_plan_text` need a memory user, so an unattended run cannot create or change plans.

## Safety

* Runs as the owner only (`user_id` of the task), never as a service user.
* Unattended: `autonomous=True` (no persona read or learned, domain-only memory search),
  workspace backend `SPARKY_SCHED_BACKEND` (default `filesystem`: file tools **without** shell
  `execute`; `shell` is never honored for an unattended run, it is coerced to `filesystem` with a logged warning because nobody can approve commands), model-call limit `SPARKY_SCHED_MAX_MODEL_CALLS` (default 60) on top of the
  usual tool-call limit.
* The scheduling tools are not given to scheduled runs, sub-agents or autonomous worker
  tasks, so a schedule cannot create schedules.
* In chat, the scheduling tools that change something refuse unless the turn was started by a
  message the user typed, and, like `remember`, they check that the user's OWN words of this
  turn express scheduling intent (`user_text_asks_for_schedule`: remind, schedule, every,
  daily, weekly, each morning, at 9am, recurring, ...), so text planted by an injected page
  or document cannot create a live schedule. When the intent is missing:
  `create_schedule` creates the task **paused** (`enabled = false`) and tells the agent to
  say it waits for the user to enable it on the Tasks page; `update_schedule` changes to the
  prompt or timing, resuming (`enabled=true`), and `run_schedule_now` are refused (the agent
  must ask the user). `delete_schedule`, pausing and renaming are always allowed.
* Every user-facing operation is scoped to the caller; a foreign id is a 404 (HTTP) or
  `not_found` (MCP) and never confirms existence.
* Resource events carry only the kind, action and id.

## HTTP API

JWT (Bearer), user scoped, foreign id is `404`, invalid input is `400`, a task that is
already queued or running when `run` is called is `409`. Source:
`servers/chat/routes/scheduled_tasks.py`.

| Method and path | Body / query | Response |
|---|---|---|
| `GET /api/scheduled-tasks` | | `{tasks: [Task]}` |
| `POST /api/scheduled-tasks` | Spec | `201` Task |
| `GET /api/scheduled-tasks/{id}` | | Task |
| `PATCH /api/scheduled-tasks/{id}` | any of `name, prompt, schedule, enabled, model, chat_mode` | Task |
| `DELETE /api/scheduled-tasks/{id}` | | `{ok: true}` |
| `POST /api/scheduled-tasks/{id}/run` | | `202 {run_id}` |
| `POST /api/scheduled-tasks/{id}/pause` / `resume` | | Task |
| `GET /api/scheduled-tasks/{id}/runs?limit=&before=` | `before`: a run id or ISO timestamp (`created_at`) | `{runs: [Run]}` |
| `GET /api/scheduled-task-runs?status=&limit=&before=` | all of the user's tasks | `{runs: [Run]}` |
| `POST /api/scheduled-tasks/preview` | `{schedule}` | `{next_runs: [iso x3], human_schedule}` |

Spec: `{name, prompt, schedule: {kind: "cron"|"once"|"interval", cron?, run_at?, interval_seconds?,
timezone}, enabled: true, model?: string|null, chat_mode: "fresh"|"continue"}`.

Task: Spec fields plus `id`, `next_run_at`, `last_run_at`, `last_status`, `human_schedule`,
`continue_chat_id`, `consecutive_failures`, `created_at`, `updated_at`.

Run: `id`, `task_id`, `task_name`, `scheduled_for`, `started_at`, `finished_at`, `status`,
`chat_id`, `error`, `trigger`, `attempt`, `created_at`.

Resource events ([WebSocket protocol](websocket.md#resource-events)): `scheduled_task` (`created`, `updated`,
`deleted`; id = task id) and `scheduled_task_run` (`updated`; id = run id).

## Agent and MCP tools

* In-process agent tools (`services/schedule_tools.py`, chat turns only): `list_schedules`,
  `create_schedule`, `update_schedule`, `delete_schedule`, `run_schedule_now` (trigger
  `agent`). The user comes from the same ContextVar as the memory tools.
* MCP tools (`servers/chat/mcp/tools_tasks.py`, scope `tasks`): see [Remote MCP server](mcp-server.md); they use
  `PostgresScheduledTaskService` through the `ScheduledTaskService` protocol
  (`services/scheduled_tasks_protocol.py`), registered at chat-server and worker startup.
  Trigger `mcp` for `run_scheduled_task_now`.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `SPARKY_SCHED_SWEEP_SECONDS` | `15` | Worker sweep interval; `0` disables the sweep |
| `SPARKY_SCHED_MIN_INTERVAL_SECONDS` | `900` | Minimum gap between runs |
| `SPARKY_SCHED_MISSED_GRACE` | `86400` | Past-due runs older than this are `skipped` |
| `SPARKY_SCHED_RUN_TIMEOUT` | `900` | Seconds before a run is `timed_out` |
| `SPARKY_SCHED_BACKEND` | `filesystem` | `filesystem` or `state` for unattended runs (`shell` is coerced to `filesystem`: no one can approve commands) |
| `SPARKY_SCHED_MAX_MODEL_CALLS` | `60` | Model calls per unattended run |
| `SPARKY_SCHED_RETENTION_DAYS` | `90` | How long finished runs are kept |
| `SPARKY_SCHED_MAX_CONCURRENT` | `2` | Scheduled runs executing at once per worker process |

The worker flag `--no-scheduled-tasks` disables the sweep in that worker. Runs execute in the
background of the worker (up to `SPARKY_SCHED_MAX_CONCURRENT`), so a long run no longer delays the
sweep; per user, only one run executes at a time.

## Known limits

* Hourly-style crons (`0 * * * *`) around a daylight-saving fall-back hour: the repeated wall
  hour fires once, at its first occurrence, so the second pass of that hour is not run.
* A run in a retry back-off counts as active, so a due schedule in that window records a
  `skipped` run.
* A worker killed without a clean shutdown leaves its runs `running` until the reaper fails
  them (twice the run timeout).
