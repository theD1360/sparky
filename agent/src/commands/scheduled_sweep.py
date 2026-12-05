"""Sweep of user scheduled tasks, run from the worker loop.

Every ``SPARKY_SCHED_SWEEP_SECONDS`` (default 15, ``0`` disables) a worker:

1. claims the due tasks and creates their runs in one transaction
   (``PostgresScheduledTaskService.claim_due``; ``FOR UPDATE SKIP LOCKED`` keeps several
   workers from taking the same task) and dispatches ``RunScheduledTaskCommand`` for each;
2. re-dispatches runs that stayed ``queued`` (a lost message, a user already busy, a retry
   whose back-off elapsed, a worker at its concurrency bound), claiming each so it is sent
   at most once per 120 s across workers;
3. fails runs a dead worker left ``running``;
4. prunes finished runs older than ``SPARKY_SCHED_RETENTION_DAYS`` (90), at most hourly.

The sweep never executes a run itself, so it is cheap and safe to run on every worker.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Optional

from services.scheduled_task_service import PostgresScheduledTaskService

logger = logging.getLogger(__name__)

DEFAULT_SWEEP_SECONDS = 15.0
PRUNE_INTERVAL_SECONDS = 3600.0
_last_prune = 0.0


def sweep_seconds() -> float:
    raw = (os.getenv("SPARKY_SCHED_SWEEP_SECONDS") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_SWEEP_SECONDS
    except ValueError:
        return DEFAULT_SWEEP_SECONDS


async def sweep_scheduled_tasks(
    service: Optional[PostgresScheduledTaskService] = None,
    dispatch: Optional[Callable[[str], Awaitable[Any]]] = None,
    *,
    now: Optional[datetime] = None,
    prune: Optional[bool] = None,
) -> Dict[str, int]:
    """One sweep pass; returns counters (``claimed``, ``skipped``, ``dispatched``,
    ``redispatched``, ``reaped``, ``pruned``)."""
    global _last_prune
    service = service or PostgresScheduledTaskService()
    if dispatch is None:
        from commands.enqueue import dispatch_scheduled_run

        dispatch = dispatch_scheduled_run

    stats = {"claimed": 0, "skipped": 0, "dispatched": 0, "redispatched": 0, "reaped": 0, "pruned": 0}
    claimed = await service.claim_due(now)
    for run in claimed:
        if run["status"] == "skipped":
            stats["skipped"] += 1
            logger.info("Scheduled task %s missed beyond the grace window; run skipped", run["task_id"])
            continue
        stats["claimed"] += 1
        try:
            await dispatch(run["run_id"])
            stats["dispatched"] += 1
        except Exception as exc:
            logger.warning("Dispatch of run %s failed (will be re-dispatched): %s", run["run_id"], exc)

    fresh = {r["run_id"] for r in claimed}
    for run_id in await service.requeue_stale(now):
        if run_id not in fresh:
            try:
                await dispatch(run_id)
                stats["redispatched"] += 1
            except Exception as exc:
                logger.warning("Re-dispatch of run %s failed: %s", run_id, exc)

    stats["reaped"] = await service.reap_stale(now)

    due_prune = prune if prune is not None else (time.monotonic() - _last_prune >= PRUNE_INTERVAL_SECONDS)
    if due_prune:
        _last_prune = time.monotonic()
        stats["pruned"] = await service.prune_runs(now)
    return stats
