"""RunScheduledTask command handler: execute one queued run of a user's scheduled task.

The run row (``scheduled_task_runs``) is the unit of work. The handler is idempotent: a
redelivered message finds the run no longer ``queued`` and does nothing. The handler only
STARTS the run as a tracked background asyncio task (at most ``SPARKY_SCHED_MAX_CONCURRENT``
per worker, default 2; over the bound the run stays ``queued`` for the sweep to re-dispatch),
so a run of up to 15 minutes never blocks the worker loop. ``shutdown_scheduled_runs``
cancels and awaits them when the worker stops. See ``docs/core/scheduled_tasks.md``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any, Dict, Optional

from command_bus import Handler

from commands.commands import RunScheduledTaskCommand
from commands.handlers.run_agent_task import get_executor
from services import schedule_math as sm
from services.scheduled_task_service import (
    PostgresScheduledTaskService,
    run_timeout_seconds,
)

logger = logging.getLogger(__name__)

RETRY_DELAY_SECONDS = 300
DEFAULT_MAX_CONCURRENT = 2
# Runs in flight in this worker process (strong refs: asyncio keeps only weak ones).
_active: "set[asyncio.Task]" = set()
_TRANSIENT_NAMES = (
    "RateLimitError",
    "APIConnectionError",
    "APITimeoutError",
    "InternalServerError",
    "ServiceUnavailableError",
    "OperationalError",
    "ConnectError",
    "ReadTimeout",
    "RemoteProtocolError",
)


def is_infra_error(exc: BaseException) -> bool:
    """True for failures worth one retry (network, provider overload, database blips);
    false for agent or input problems that would just fail again."""
    if isinstance(exc, (PermissionError, ValueError, KeyError)):
        return False
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names.intersection(_TRANSIENT_NAMES):
        return True
    return getattr(exc, "status_code", None) in (429, 500, 502, 503, 504)


def max_concurrent() -> int:
    raw = (os.getenv("SPARKY_SCHED_MAX_CONCURRENT") or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_MAX_CONCURRENT
    except ValueError:
        return DEFAULT_MAX_CONCURRENT


def active_runs() -> int:
    return len(_active)


def _log_outcome(task: "asyncio.Task") -> None:
    _active.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Scheduled run task crashed: %s", exc, exc_info=exc)


async def _guarded(run_id: str) -> Dict[str, Any]:
    try:
        return await execute_run(run_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.error("Scheduled run %s crashed", run_id, exc_info=True)
        raise


def start_run(run_id: str) -> Optional["asyncio.Task"]:
    """Start ``execute_run`` in the background; ``None`` when this worker is at its bound."""
    if len(_active) >= max_concurrent():
        return None
    task = asyncio.get_running_loop().create_task(_guarded(run_id), name=f"sched-run-{run_id}")
    _active.add(task)
    task.add_done_callback(_log_outcome)
    return task


async def shutdown_scheduled_runs(timeout: float = 10.0) -> None:
    """Cancel the in-flight runs and wait for them (they record themselves as failed)."""
    tasks = list(_active)
    for task in tasks:
        task.cancel()
    if tasks:
        done, pending = await asyncio.wait(tasks, timeout=timeout)
        for task in pending:
            logger.warning("Scheduled run task %s did not stop in time", task.get_name())


def sched_backend() -> str:
    """Workspace backend of unattended runs (``SPARKY_SCHED_BACKEND``, default
    ``filesystem``: file tools without ``execute``). ``shell`` is never honoured: nobody
    can approve a command in an unattended run, so it becomes ``filesystem`` (warned)."""
    from sparky.agent_runtime import BACKEND_FILESYSTEM, BACKEND_MODES, effective_backend_mode

    mode = (os.getenv("SPARKY_SCHED_BACKEND") or BACKEND_FILESYSTEM).strip().lower()
    if mode not in BACKEND_MODES:
        return BACKEND_FILESYSTEM
    return effective_backend_mode(mode, unattended=True)


def chat_title(name: str, run: Dict[str, Any]) -> str:
    when = sm.aware(run.get("scheduled_for") or sm.utcnow())
    try:
        when = when.astimezone(sm.parse_timezone(run.get("timezone")))
    except ValueError:
        pass
    return f"{name} · {when:%b %d, %H:%M}"


class RunScheduledTaskHandler(Handler):
    """Run one queued ``scheduled_task_runs`` row as its owner."""

    async def process(self, message: RunScheduledTaskCommand) -> Dict[str, Any]:
        if start_run(message.run_id) is None:
            logger.info("Scheduled run %s left queued: worker is at its concurrency bound", message.run_id)
            return {"status": "deferred", "reason": "worker_busy", "run_id": message.run_id}
        return {"status": "started", "run_id": message.run_id}


async def execute_run(
    run_id: str,
    service: Optional[PostgresScheduledTaskService] = None,
    executor: Any = None,
) -> Dict[str, Any]:
    service = service or PostgresScheduledTaskService()
    executor = executor or get_executor()
    if executor is None:
        raise RuntimeError("AgentTaskExecutor not initialized in worker; cannot run task")

    run = await service.load_run(run_id)
    if run is None:
        return {"status": "skipped", "reason": "not_found", "run_id": run_id}

    started = await service.begin_run(run_id)
    if started != "started":
        logger.info("Scheduled run %s not started: %s", run_id, started)
        return {"status": "skipped", "reason": started, "run_id": run_id}

    user_id = run["user_id"]
    # Section 7: only for an account that still exists and is enabled.
    if not await service.user_is_active(user_id):
        await _finish(service, run_id, "failed", "the owner's account is disabled or deleted", None)
        return {"status": "failed", "run_id": run_id}

    chat_id: Optional[str] = None
    try:
        chat_id = await _chat_for(run, executor)
        await executor.prepare_scheduled_chat(
            user_id=user_id,
            chat_id=chat_id,
            chat_name=chat_title(run["name"], run),
            task_id=run["task_id"],
            run_id=run_id,
        )
        await service.set_run_chat(
            run_id,
            chat_id,
            task_id=run["task_id"],
            continue_chat=run["chat_mode"] == "continue",
        )
        await asyncio.wait_for(
            executor.run_scheduled_prompt(
                user_id=user_id,
                prompt=run["prompt"],
                chat_id=chat_id,
                chat_name=chat_title(run["name"], run),
                run_id=run_id,
                model=run.get("model"),
                backend_mode=sched_backend(),
            ),
            timeout=run_timeout_seconds(),
        )
    except asyncio.CancelledError:
        await _finish(service, run_id, "failed", "the worker stopped before the run finished", chat_id)
        raise
    except asyncio.TimeoutError:
        await _finish(
            service, run_id, "timed_out", f"timed out after {run_timeout_seconds()} seconds", chat_id
        )
        return {"status": "timed_out", "run_id": run_id, "chat_id": chat_id}
    except Exception as exc:
        logger.error("Scheduled run %s failed: %s", run_id, exc, exc_info=True)
        message = f"{type(exc).__name__}: {exc}"
        if is_infra_error(exc):
            try:
                # Same run row goes back to queued (attempt 2, same chat): it stays
                # non-terminal, so nothing reports a final outcome for attempt 1.
                if await service.queue_retry(
                    run_id, RETRY_DELAY_SECONDS, f"attempt 1 failed, retrying: {message}"
                ):
                    return {"status": "retrying", "run_id": run_id, "attempt": 2, "chat_id": chat_id}
            except KeyError:
                return {"status": "skipped", "reason": "gone", "run_id": run_id}
        if not await _finish(service, run_id, "failed", message, chat_id):
            return {"status": "skipped", "reason": "gone", "run_id": run_id}
        return {"status": "failed", "run_id": run_id}
    if not await _finish(service, run_id, "succeeded", None, chat_id):
        return {"status": "skipped", "reason": "gone", "run_id": run_id}
    return {"status": "succeeded", "run_id": run_id, "chat_id": chat_id}


async def _finish(service: Any, run_id: str, status: str, error: Optional[str], chat_id: Optional[str]) -> bool:
    """``finish_run`` that treats a run or task deleted mid-run as a clean no-op."""
    try:
        result = await service.finish_run(run_id, status, error, chat_id)
    except KeyError:
        logger.info("Scheduled run %s vanished before it finished (task deleted?)", run_id)
        return False
    return bool(result.get("applied", True))


async def _chat_for(run: Dict[str, Any], executor: Any) -> str:
    """The chat this run writes to: the task's live chat in ``continue`` mode while it still
    exists, otherwise a new one. A retried attempt keeps the chat attempt 1 started."""
    if run.get("chat_id") and await executor.chat_exists(run["chat_id"]):
        return run["chat_id"]
    if run["chat_mode"] == "continue" and run.get("continue_chat_id"):
        if await executor.chat_exists(run["continue_chat_id"]):
            return run["continue_chat_id"]
    return str(uuid.uuid4())
