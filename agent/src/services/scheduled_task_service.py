"""Scheduled tasks stored in Postgres: user-facing CRUD plus the run lifecycle.

``PostgresScheduledTaskService`` implements the ``ScheduledTaskService`` protocol
(``services/scheduled_tasks_protocol.py``) and adds what the HTTP API and the
scheduler need: ``get``, ``list_runs``, ``list_run_feed``, ``preview`` (user-facing),
and ``claim_due`` / ``begin_run`` / ``finish_run`` / ``requeue_stale`` / ``reap_stale``
/ ``prune_runs`` (scheduler and run handler). See ``docs/core/scheduled_tasks.md``.

Every user-facing method takes the owner's ``user_id`` first and only ever touches that
user's rows; an unknown or foreign id raises ``KeyError`` (HTTP 404). Invalid input raises
``ValueError``; ``ConflictError`` (a ``ValueError``) signals a state conflict (HTTP 409).

All SQL is plain statements through the shared async engine: claims and run transitions
are single transactions, so several workers sweeping at once never run a task twice.
"""

from __future__ import annotations

import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Dict, List, Optional

from sqlalchemy import text

from events.resource_events import emit_resource_event
from services import schedule_math as sm

logger = logging.getLogger(__name__)

CHAT_MODES = ("fresh", "continue")
RUN_TRIGGERS = ("scheduled", "manual", "mcp", "agent")
RUN_STATUSES = ("queued", "running", "succeeded", "failed", "timed_out", "skipped")
TERMINAL_STATUSES = ("succeeded", "failed", "timed_out", "skipped")

MAX_TASKS_PER_USER = 25
MAX_PROMPT_CHARS = 8000
MAX_NAME_CHARS = 120
MAX_ERROR_CHARS = 2000
AUTO_PAUSE_FAILURES = 5
DEFAULT_MISSED_GRACE_SECONDS = 24 * 3600
DEFAULT_RUN_TIMEOUT_SECONDS = 900
DEFAULT_RETENTION_DAYS = 90
QUEUED_REDISPATCH_SECONDS = 120
MAX_PAGE = 200


class ConflictError(ValueError):
    """The request conflicts with the current state (e.g. the task is already running)."""


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def missed_grace_seconds() -> int:
    return max(0, _int_env("SPARKY_SCHED_MISSED_GRACE", DEFAULT_MISSED_GRACE_SECONDS))


def run_timeout_seconds() -> int:
    return max(1, _int_env("SPARKY_SCHED_RUN_TIMEOUT", DEFAULT_RUN_TIMEOUT_SECONDS))


def retention_days() -> int:
    return max(1, _int_env("SPARKY_SCHED_RETENTION_DAYS", DEFAULT_RETENTION_DAYS))


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return sm.aware(value).astimezone(sm.UTC).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


@asynccontextmanager
async def _session() -> AsyncIterator[Any]:
    from database.database import get_database_manager

    manager = get_database_manager()
    if not manager.engine:
        await manager.connect()
    async with manager.get_session() as s:
        yield s


def _schedule_of(row: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"kind": row["schedule_kind"], "timezone": row["timezone"]}
    if row["schedule_kind"] == "cron":
        out["cron"] = row["cron_expr"]
    elif row["schedule_kind"] == "once":
        out["run_at"] = _iso(row["run_at"])
    else:
        out["interval_seconds"] = row["interval_seconds"]
    return out


def _normalized_of(row: Any) -> Dict[str, Any]:
    """The row's schedule in the form ``schedule_math`` works with (datetimes, not strings)."""
    out: Dict[str, Any] = {"kind": row["schedule_kind"], "timezone": row["timezone"]}
    if row["schedule_kind"] == "cron":
        out["cron"] = row["cron_expr"]
    elif row["schedule_kind"] == "once":
        out["run_at"] = sm.aware(row["run_at"])
    else:
        out["interval_seconds"] = row["interval_seconds"]
    return out


def task_dict(row: Any) -> Dict[str, Any]:
    """HTTP/MCP shape of a ``scheduled_tasks`` row."""
    return {
        "id": row["id"],
        "name": row["name"],
        "prompt": row["prompt"],
        "schedule": _schedule_of(row),
        "enabled": bool(row["enabled"]),
        "model": row["model"],
        "chat_mode": row["chat_mode"],
        "next_run_at": _iso(row["next_run_at"]),
        "last_run_at": _iso(row["last_run_at"]),
        "last_status": row["last_status"],
        "human_schedule": sm.human_schedule(_normalized_of(row)),
        "continue_chat_id": row["continue_chat_id"],
        "consecutive_failures": row["consecutive_failures"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


def run_dict(row: Any) -> Dict[str, Any]:
    """HTTP/MCP shape of a ``scheduled_task_runs`` row (joined with the task name)."""
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "task_name": row.get("task_name") if hasattr(row, "get") else row["task_name"],
        "scheduled_for": _iso(row["scheduled_for"]),
        "started_at": _iso(row["started_at"]),
        "finished_at": _iso(row["finished_at"]),
        "status": row["status"],
        "chat_id": row["chat_id"],
        "error": row["error"],
        "trigger": row["trigger"],
        "attempt": row["attempt"],
        "created_at": _iso(row["created_at"]),
    }


def _clean_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("name is required")
    name = " ".join(value.split())
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"name is longer than {MAX_NAME_CHARS} characters")
    return name


def _clean_prompt(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("prompt is required")
    if len(value) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt is longer than {MAX_PROMPT_CHARS} characters")
    return value.strip()


def _clean_model(value: Any) -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    from services.model_catalog import is_allowed_model

    if not isinstance(value, str) or not is_allowed_model(value):
        raise ValueError(f"model {value!r} is not available")
    return value.strip()


def _clean_chat_mode(value: Any) -> str:
    if value not in CHAT_MODES:
        raise ValueError(f"chat_mode must be one of {', '.join(CHAT_MODES)}")
    return value


def _comparable(schedule: Dict[str, Any]) -> tuple:
    return (
        schedule["kind"],
        schedule["timezone"],
        schedule.get("cron"),
        schedule.get("run_at"),
        schedule.get("interval_seconds"),
    )


def _spec_schedule(spec: Dict[str, Any], current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Normalised schedule from a spec/patch (a top-level ``timezone`` applies to it)."""
    raw = spec.get("schedule", current)
    if isinstance(raw, dict) and spec.get("timezone") and "timezone" not in raw:
        raw = {**raw, "timezone": spec["timezone"]}
    elif isinstance(raw, str):
        raw = {"kind": "cron", "cron": raw, "timezone": spec.get("timezone")}
    schedule = sm.normalize_schedule(raw)
    return schedule


class PostgresScheduledTaskService:
    """``ScheduledTaskService`` backed by the ``scheduled_tasks`` tables."""

    # ----------------------------------------------------------------- queries

    async def list(self, user_id: str) -> List[Dict[str, Any]]:
        async with _session() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT * FROM scheduled_tasks WHERE user_id = :u "
                        "ORDER BY created_at DESC, id"
                    ),
                    {"u": user_id},
                )
            ).mappings().all()
        return [task_dict(r) for r in rows]

    async def get(self, user_id: str, task_id: str) -> Dict[str, Any]:
        async with _session() as s:
            row = await self._owned(s, user_id, task_id)
        return task_dict(row)

    @staticmethod
    async def _owned(s: Any, user_id: str, task_id: str, *, lock: bool = False) -> Any:
        row = (
            await s.execute(
                text(
                    "SELECT * FROM scheduled_tasks WHERE id = :i AND user_id = :u"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"i": str(task_id), "u": user_id},
            )
        ).mappings().first()
        if row is None:
            raise KeyError(task_id)
        return row

    async def list_runs(
        self,
        user_id: str,
        task_id: str,
        limit: int = 20,
        before: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Newest-first runs of one task. ``before`` is a run id or an ISO timestamp
        (``created_at``): only older runs are returned."""
        async with _session() as s:
            await self._owned(s, user_id, task_id)
            return await self._runs(s, user_id, task_id=task_id, limit=limit, before=before)

    async def list_run_feed(
        self,
        user_id: str,
        status: Optional[str] = None,
        limit: int = 20,
        before: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Newest-first runs across all of the user's tasks."""
        if status is not None and status not in RUN_STATUSES:
            raise ValueError(f"status must be one of {', '.join(RUN_STATUSES)}")
        async with _session() as s:
            return await self._runs(s, user_id, status=status, limit=limit, before=before)

    @staticmethod
    async def _runs(
        s: Any,
        user_id: str,
        *,
        task_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 20,
        before: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), MAX_PAGE))
        where = ["r.user_id = :u"]
        params: Dict[str, Any] = {"u": user_id, "lim": limit}
        if task_id is not None:
            where.append("r.task_id = :t")
            params["t"] = str(task_id)
        if status is not None:
            where.append("r.status = :st")
            params["st"] = status
        if before:
            cutoff: Optional[datetime] = None
            found = (
                await s.execute(
                    text("SELECT created_at FROM scheduled_task_runs WHERE id = :i AND user_id = :u"),
                    {"i": before, "u": user_id},
                )
            ).first()
            if found:
                cutoff = found[0]
            else:
                try:
                    cutoff = sm.aware(datetime.fromisoformat(before.replace("Z", "+00:00")))
                except ValueError:
                    raise ValueError("before must be a run id or an ISO 8601 timestamp")
            where.append("r.created_at < :b")
            params["b"] = cutoff
        rows = (
            await s.execute(
                text(
                    "SELECT r.*, t.name AS task_name FROM scheduled_task_runs r "
                    "JOIN scheduled_tasks t ON t.id = r.task_id "
                    f"WHERE {' AND '.join(where)} "
                    "ORDER BY r.created_at DESC, r.id DESC LIMIT :lim"
                ),
                params,
            )
        ).mappings().all()
        return [run_dict(dict(r)) for r in rows]

    async def get_run(self, user_id: str, run_id: str) -> Dict[str, Any]:
        async with _session() as s:
            row = (
                await s.execute(
                    text(
                        "SELECT r.*, t.name AS task_name FROM scheduled_task_runs r "
                        "JOIN scheduled_tasks t ON t.id = r.task_id "
                        "WHERE r.id = :i AND r.user_id = :u"
                    ),
                    {"i": str(run_id), "u": user_id},
                )
            ).mappings().first()
        if row is None:
            raise KeyError(run_id)
        return run_dict(dict(row))

    async def preview(self, user_id: str, schedule: Any, count: int = 3) -> Dict[str, Any]:
        """Next runs and a human description of a schedule that is not saved."""
        normalized = sm.normalize_schedule(schedule)
        sm.check_once_in_future(normalized)
        sm.check_min_interval(normalized)
        return {
            "next_runs": [_iso(d) for d in sm.upcoming(normalized, count)],
            "human_schedule": sm.human_schedule(normalized),
        }

    # --------------------------------------------------------------- mutations

    async def create(self, user_id: str, spec: Dict[str, Any]) -> Dict[str, Any]:
        name = _clean_name(spec.get("name"))
        prompt = _clean_prompt(spec.get("prompt"))
        schedule = _spec_schedule(spec)
        sm.check_once_in_future(schedule)
        sm.check_min_interval(schedule)
        enabled = bool(spec.get("enabled", True))
        model = _clean_model(spec.get("model"))
        chat_mode = _clean_chat_mode(spec.get("chat_mode", "fresh"))
        now = sm.utcnow()
        next_at = sm.next_run(schedule, now) if enabled else None
        task_id = _new_id()
        async with _session() as s:
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"sched:{user_id}"}
            )
            count = (
                await s.execute(
                    text("SELECT count(*) FROM scheduled_tasks WHERE user_id = :u"),
                    {"u": user_id},
                )
            ).scalar_one()
            if count >= MAX_TASKS_PER_USER:
                raise ValueError(f"at most {MAX_TASKS_PER_USER} scheduled tasks are allowed")
            await s.execute(
                text(
                    "INSERT INTO scheduled_tasks (id, user_id, name, prompt, schedule_kind, "
                    "cron_expr, run_at, interval_seconds, timezone, enabled, model, chat_mode, "
                    "next_run_at, consecutive_failures, created_at, updated_at) VALUES "
                    "(:id, :u, :name, :prompt, :kind, :cron, :run_at, :iv, :tz, :en, :model, "
                    ":mode, :next, 0, :now, :now)"
                ),
                {
                    "id": task_id, "u": user_id, "name": name, "prompt": prompt,
                    "kind": schedule["kind"], "cron": schedule.get("cron"),
                    "run_at": schedule.get("run_at"), "iv": schedule.get("interval_seconds"),
                    "tz": schedule["timezone"], "en": enabled, "model": model,
                    "mode": chat_mode, "next": next_at, "now": now,
                },
            )
            row = await self._owned(s, user_id, task_id)
        await emit_resource_event("scheduled_task", "created", id=task_id, user_id=user_id)
        return task_dict(row)

    async def update(self, user_id: str, task_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        async with _session() as s:
            row = await self._owned(s, user_id, task_id, lock=True)
            sets: Dict[str, Any] = {}
            if "name" in patch:
                sets["name"] = _clean_name(patch["name"])
            if "prompt" in patch:
                sets["prompt"] = _clean_prompt(patch["prompt"])
            if "model" in patch:
                sets["model"] = _clean_model(patch["model"])
            if "chat_mode" in patch:
                sets["chat_mode"] = _clean_chat_mode(patch["chat_mode"])
                if sets["chat_mode"] == "fresh":
                    sets["continue_chat_id"] = None
            enabled = bool(patch["enabled"]) if "enabled" in patch else bool(row["enabled"])

            now = sm.utcnow()
            schedule = _normalized_of(row)
            reschedule = False
            if "schedule" in patch or "timezone" in patch:
                current = _schedule_of(row)
                candidate = patch.get("schedule")
                if candidate is None:
                    candidate = {**current, "timezone": patch["timezone"]}
                    if current["kind"] == "once":
                        candidate["run_at"] = current["run_at"]
                candidate = _spec_schedule({**patch, "schedule": candidate})
                # An identical schedule is "unchanged": no reschedule, and no re-validation
                # (a finished one-time task keeps its past run_at and can still be renamed).
                if _comparable(candidate) != _comparable(_normalized_of(row)):
                    reschedule = True
                    schedule = candidate
                    sm.check_min_interval(schedule)
                    if schedule["kind"] == "once":
                        sm.check_once_in_future(schedule)
                    sets.update(
                        schedule_kind=schedule["kind"],
                        cron_expr=schedule.get("cron"),
                        run_at=schedule.get("run_at"),
                        interval_seconds=schedule.get("interval_seconds"),
                        timezone=schedule["timezone"],
                    )
            resumed = enabled and not row["enabled"]
            if not enabled:
                sets["next_run_at"] = None
            elif reschedule or resumed:
                nxt = sm.next_run(schedule, now)
                if nxt is None:
                    raise ValueError("a one-time task that has already run needs a new time")
                sets["next_run_at"] = nxt
                if resumed:
                    sets["consecutive_failures"] = 0
            sets["enabled"] = enabled
            sets["updated_at"] = now
            assignments = ", ".join(f"{k} = :{k}" for k in sets)
            await s.execute(
                text(f"UPDATE scheduled_tasks SET {assignments} WHERE id = :_id"),
                {**sets, "_id": row["id"]},
            )
            updated = await self._owned(s, user_id, task_id)
        await emit_resource_event("scheduled_task", "updated", id=row["id"], user_id=user_id)
        return task_dict(updated)

    async def delete(self, user_id: str, task_id: str) -> None:
        async with _session() as s:
            row = await self._owned(s, user_id, task_id, lock=True)
            await s.execute(text("DELETE FROM scheduled_tasks WHERE id = :i"), {"i": row["id"]})
        await emit_resource_event("scheduled_task", "deleted", id=row["id"], user_id=user_id)

    async def run_now(self, user_id: str, task_id: str, trigger: str = "manual") -> str:
        """Queue a run immediately (even when the task is paused); returns the run id."""
        if trigger not in RUN_TRIGGERS:
            raise ValueError(f"unknown trigger {trigger!r}")
        now = sm.utcnow()
        run_id = _new_id()
        async with _session() as s:
            row = await self._owned(s, user_id, task_id, lock=True)
            active = (
                await s.execute(
                    text(
                        "SELECT 1 FROM scheduled_task_runs WHERE task_id = :t "
                        "AND status IN ('queued', 'running') LIMIT 1"
                    ),
                    {"t": row["id"]},
                )
            ).first()
            if active:
                raise ConflictError("this task is already queued or running")
            await s.execute(
                text(
                    "INSERT INTO scheduled_task_runs (id, task_id, user_id, scheduled_for, "
                    "status, trigger, attempt, created_at) VALUES "
                    "(:id, :t, :u, :now, 'queued', :trig, 1, :now)"
                ),
                {"id": run_id, "t": row["id"], "u": user_id, "now": now, "trig": trigger},
            )
            await s.execute(
                text(
                    "UPDATE scheduled_tasks SET last_status = 'queued', last_run_at = :now, "
                    "updated_at = :now WHERE id = :t"
                ),
                {"now": now, "t": row["id"]},
            )
        await emit_resource_event("scheduled_task_run", "updated", id=run_id, user_id=user_id)
        await emit_resource_event("scheduled_task", "updated", id=row["id"], user_id=user_id)
        from commands.enqueue import dispatch_scheduled_run

        await dispatch_scheduled_run(run_id)
        return run_id

    # ------------------------------------------------- scheduler / run handler

    async def claim_due(
        self, now: Optional[datetime] = None, limit: int = 20
    ) -> List[Dict[str, Any]]:
        """Claim the tasks due at ``now`` and create their runs, in ONE transaction.

        ``FOR UPDATE SKIP LOCKED`` makes concurrent sweeps take disjoint tasks. The task's
        ``next_run_at`` moves to the first fire after ``now`` (a missed window therefore
        yields one catch-up run, not one per missed fire); a run later than the grace
        window is recorded as ``skipped`` instead of queued. A task that cannot be
        rescheduled is paused. Returns the new runs (``queued`` ones need dispatching).
        """
        now = now or sm.utcnow()
        grace = timedelta(seconds=missed_grace_seconds())
        created: List[Dict[str, Any]] = []
        touched: List[tuple] = []
        async with _session() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT * FROM scheduled_tasks WHERE enabled AND next_run_at IS NOT NULL "
                        "AND next_run_at <= :now ORDER BY next_run_at LIMIT :lim "
                        "FOR UPDATE SKIP LOCKED"
                    ),
                    {"now": now, "lim": limit},
                )
            ).mappings().all()
            for row in rows:
                due = sm.aware(row["next_run_at"])
                schedule = _normalized_of(row)
                enabled = True
                try:
                    if schedule["kind"] == "once":
                        nxt, enabled = None, False
                    elif schedule["kind"] == "interval":
                        nxt = sm.next_run(schedule, now, anchor=due)
                    else:
                        nxt = sm.next_run(schedule, now)
                except ValueError:
                    logger.warning("Scheduled task %s cannot be rescheduled; pausing", row["id"])
                    nxt, enabled = None, False
                missed = (now - due) > grace
                active = (
                    await s.execute(
                        text(
                            "SELECT 1 FROM scheduled_task_runs WHERE task_id = :t "
                            "AND status IN ('queued', 'running') LIMIT 1"
                        ),
                        {"t": row["id"]},
                    )
                ).first()
                skipped = missed or bool(active)
                keep_status = bool(active) and not missed
                skip_reason = (
                    "missed: the server was not running when this was due"
                    if missed
                    else "previous run still active"
                )
                run_id = _new_id()
                await s.execute(
                    text(
                        "INSERT INTO scheduled_task_runs (id, task_id, user_id, scheduled_for, "
                        "started_at, finished_at, status, error, trigger, attempt, created_at) "
                        "VALUES (:id, :t, :u, :due, :st, :fin, :status, :err, 'scheduled', 1, :now)"
                    ),
                    {
                        "id": run_id, "t": row["id"], "u": row["user_id"], "due": due,
                        "st": None, "fin": now if skipped else None,
                        "status": "skipped" if skipped else "queued",
                        "err": skip_reason if skipped else None,
                        "now": now,
                    },
                )
                await s.execute(
                    text(
                        "UPDATE scheduled_tasks SET next_run_at = :nxt, enabled = :en, "
                        "last_run_at = CASE WHEN :skipped THEN last_run_at ELSE :now END, "
                        "last_status = CASE WHEN :keep THEN last_status ELSE :ls END, "
                        "updated_at = :now WHERE id = :t"
                    ),
                    {
                        "nxt": nxt, "en": enabled, "skipped": skipped, "keep": keep_status, "now": now,
                        "ls": "skipped" if skipped else "queued", "t": row["id"],
                    },
                )
                created.append(
                    {
                        "run_id": run_id,
                        "task_id": row["id"],
                        "user_id": row["user_id"],
                        "status": "skipped" if skipped else "queued",
                    }
                )
                touched.append((row["id"], row["user_id"], run_id))
        for task_id, user_id, run_id in touched:
            await emit_resource_event("scheduled_task_run", "updated", id=run_id, user_id=user_id)
            await emit_resource_event("scheduled_task", "updated", id=task_id, user_id=user_id)
        return created

    async def load_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Run plus the task fields the handler needs (``None`` when either is gone)."""
        async with _session() as s:
            row = (
                await s.execute(
                    text(
                        "SELECT r.id AS run_id, r.status, r.attempt, r.trigger, r.scheduled_for, r.chat_id, "
                        "r.user_id, r.task_id, t.name, t.prompt, t.model, t.chat_mode, "
                        "t.continue_chat_id, t.timezone FROM scheduled_task_runs r "
                        "JOIN scheduled_tasks t ON t.id = r.task_id WHERE r.id = :i"
                    ),
                    {"i": run_id},
                )
            ).mappings().first()
        return dict(row) if row else None

    async def begin_run(self, run_id: str, now: Optional[datetime] = None) -> str:
        """Move a queued run to ``running``. Returns ``started``, ``gone`` (not queued any
        more: redelivery), ``deferred`` (the user already has a run in progress, or the
        retry back-off has not elapsed)."""
        now = now or sm.utcnow()
        stale_after = now - timedelta(seconds=2 * run_timeout_seconds())
        async with _session() as s:
            row = (
                await s.execute(
                    text("SELECT user_id FROM scheduled_task_runs WHERE id = :i"), {"i": run_id}
                )
            ).first()
            if row is None:
                return "gone"
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"sched:{row[0]}"}
            )
            run = (
                await s.execute(
                    text(
                        "SELECT status, not_before FROM scheduled_task_runs WHERE id = :i FOR UPDATE"
                    ),
                    {"i": run_id},
                )
            ).first()
            if run is None or run[0] != "queued":
                return "gone"
            if run[1] is not None and sm.aware(run[1]) > now:
                return "deferred"
            busy = (
                await s.execute(
                    text(
                        "SELECT 1 FROM scheduled_task_runs WHERE user_id = :u AND status = 'running' "
                        "AND id <> :i AND started_at > :stale LIMIT 1"
                    ),
                    {"u": row[0], "i": run_id, "stale": stale_after},
                )
            ).first()
            if busy:
                return "deferred"
            await s.execute(
                text(
                    "UPDATE scheduled_task_runs SET status = 'running', started_at = :now "
                    "WHERE id = :i"
                ),
                {"now": now, "i": run_id},
            )
            await s.execute(
                text(
                    "UPDATE scheduled_tasks SET last_status = 'running', updated_at = :now "
                    "WHERE id = (SELECT task_id FROM scheduled_task_runs WHERE id = :i)"
                ),
                {"now": now, "i": run_id},
            )
        return "started"

    async def set_run_chat(self, run_id: str, chat_id: str, *, task_id: str, continue_chat: bool) -> None:
        async with _session() as s:
            await s.execute(
                text("UPDATE scheduled_task_runs SET chat_id = :c WHERE id = :i"),
                {"c": chat_id, "i": run_id},
            )
            if continue_chat:
                await s.execute(
                    text("UPDATE scheduled_tasks SET continue_chat_id = :c WHERE id = :t"),
                    {"c": chat_id, "t": task_id},
                )

    async def finish_run(
        self,
        run_id: str,
        status: str,
        error: Optional[str] = None,
        chat_id: Optional[str] = None,
        now: Optional[datetime] = None,
        count_failure: bool = True,
    ) -> Dict[str, Any]:
        """Record the outcome of a running run and update the task.

        A success resets the task's failure streak; ``failed`` / ``timed_out`` extend it and
        the task is paused (``enabled = false``) after ``AUTO_PAUSE_FAILURES`` in a row.
        ``count_failure=False`` (a failure that is being retried) leaves the streak alone.
        Only a run that is still ``running`` is updated (a run the reaper already failed, or
        one finished twice, keeps its first outcome): then ``applied`` is false. Raises
        ``KeyError`` when the run (or its task) no longer exists.
        Returns ``{"task_id", "user_id", "auto_paused", "applied"}``.
        """
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"not a final status: {status!r}")
        now = now or sm.utcnow()
        error = (error or None) and error[:MAX_ERROR_CHARS]
        async with _session() as s:
            run = (
                await s.execute(
                    text(
                        "UPDATE scheduled_task_runs SET status = :st, finished_at = :now, "
                        "error = :err, chat_id = COALESCE(:chat, chat_id) "
                        "WHERE id = :i AND status = 'running' RETURNING task_id, user_id"
                    ),
                    {"st": status, "now": now, "err": error, "chat": chat_id, "i": run_id},
                )
            ).first()
            if run is None:
                exists = (
                    await s.execute(
                        text("SELECT 1 FROM scheduled_task_runs WHERE id = :i"), {"i": run_id}
                    )
                ).first()
                if exists is None:
                    raise KeyError(run_id)
                return {"task_id": None, "user_id": None, "auto_paused": False, "applied": False}
            task_id, user_id = run
            task = (
                await s.execute(
                    text("SELECT consecutive_failures, enabled FROM scheduled_tasks WHERE id = :t FOR UPDATE"),
                    {"t": task_id},
                )
            ).first()
            auto_paused = False
            if task is not None:
                if status == "succeeded":
                    failures = 0
                else:
                    failures = task[0] + (1 if count_failure else 0)
                paused = (
                    status != "succeeded"
                    and count_failure
                    and failures >= AUTO_PAUSE_FAILURES
                    and task[1]
                )
                auto_paused = bool(paused)
                await s.execute(
                    text(
                        "UPDATE scheduled_tasks SET last_status = :st, consecutive_failures = :f, "
                        "enabled = CASE WHEN :paused THEN false ELSE enabled END, "
                        "next_run_at = CASE WHEN :paused THEN NULL ELSE next_run_at END, "
                        "updated_at = :now WHERE id = :t"
                    ),
                    {"st": status, "f": failures, "paused": auto_paused, "now": now, "t": task_id},
                )
        await emit_resource_event("scheduled_task_run", "updated", id=run_id, user_id=user_id)
        await emit_resource_event("scheduled_task", "updated", id=task_id, user_id=user_id)
        return {"task_id": task_id, "user_id": user_id, "auto_paused": auto_paused, "applied": True}

    async def queue_retry(
        self, run_id: str, delay_seconds: int, error: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> bool:
        """Put a ``running`` run back to ``queued`` for a second attempt after ``delay_seconds``.

        The SAME run row is reused (``attempt`` goes to 2, its chat is kept), so the run
        stays non-terminal until the final attempt and the UI only reports a final
        outcome. Returns false when it already is the second attempt or the run is gone
        or no longer running (then the caller records the failure instead).
        """
        now = now or sm.utcnow()
        error = (error or None) and error[:MAX_ERROR_CHARS]
        async with _session() as s:
            row = (
                await s.execute(
                    text(
                        "UPDATE scheduled_task_runs SET status = 'queued', attempt = attempt + 1, "
                        "not_before = :nb, started_at = NULL, last_dispatched_at = NULL, "
                        "error = :err WHERE id = :i AND status = 'running' AND attempt < 2 "
                        "RETURNING task_id, user_id"
                    ),
                    {"nb": now + timedelta(seconds=delay_seconds), "err": error, "i": run_id},
                )
            ).first()
            if row is None:
                return False
            await s.execute(
                text(
                    "UPDATE scheduled_tasks SET last_status = 'queued', updated_at = :now "
                    "WHERE id = :t"
                ),
                {"now": now, "t": row[0]},
            )
        await emit_resource_event("scheduled_task_run", "updated", id=run_id, user_id=row[1])
        await emit_resource_event("scheduled_task", "updated", id=row[0], user_id=row[1])
        return True

    async def requeue_stale(self, now: Optional[datetime] = None, limit: int = 50) -> List[str]:
        """Claim queued runs whose dispatch message may have been lost (queued longer than
        ``QUEUED_REDISPATCH_SECONDS``; retries wait for their ``not_before``) and return
        their ids for re-dispatch.

        The claim is an UPDATE of ``last_dispatched_at`` (``FOR UPDATE SKIP LOCKED``), so a
        run is handed out at most once per ``QUEUED_REDISPATCH_SECONDS`` across all workers.
        """
        now = now or sm.utcnow()
        age = float(QUEUED_REDISPATCH_SECONDS)
        async with _session() as s:
            rows = (
                await s.execute(
                    text(
                        "UPDATE scheduled_task_runs SET last_dispatched_at = :now WHERE id IN ("
                        "SELECT id FROM scheduled_task_runs WHERE status = 'queued' "
                        "AND COALESCE(not_before, created_at + make_interval(secs => :age)) <= :now "
                        "AND (last_dispatched_at IS NULL "
                        "OR last_dispatched_at <= :now - make_interval(secs => :age)) "
                        "ORDER BY created_at LIMIT :lim FOR UPDATE SKIP LOCKED) RETURNING id, created_at"
                    ),
                    {"age": age, "now": now, "lim": limit},
                )
            ).all()
        return [r[0] for r in sorted(rows, key=lambda r: r[1])]

    async def reap_stale(self, now: Optional[datetime] = None) -> int:
        """Fail runs left ``running`` by a worker that died (longer than twice the timeout)."""
        now = now or sm.utcnow()
        cutoff = now - timedelta(seconds=2 * run_timeout_seconds())
        async with _session() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id FROM scheduled_task_runs WHERE status = 'running' "
                        "AND started_at < :cutoff"
                    ),
                    {"cutoff": cutoff},
                )
            ).all()
        for (run_id,) in rows:
            try:
                await self.finish_run(run_id, "failed", "the worker stopped before the run finished", now=now)
            except KeyError:
                pass
        return len(rows)

    async def prune_runs(self, now: Optional[datetime] = None) -> int:
        """Delete finished runs older than the retention window (default 90 days)."""
        now = now or sm.utcnow()
        cutoff = now - timedelta(days=retention_days())
        async with _session() as s:
            result = await s.execute(
                text(
                    "DELETE FROM scheduled_task_runs WHERE status IN "
                    "('succeeded', 'failed', 'timed_out', 'skipped') AND created_at < :cutoff"
                ),
                {"cutoff": cutoff},
            )
        return result.rowcount or 0

    async def user_is_active(self, user_id: str) -> bool:
        async with _session() as s:
            row = (
                await s.execute(
                    text("SELECT is_active FROM users WHERE id = :u"), {"u": user_id}
                )
            ).first()
        return bool(row and row[0])
