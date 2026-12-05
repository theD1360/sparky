"""Agent-facing scheduling tools: ``list_schedules``, ``create_schedule``,
``update_schedule``, ``delete_schedule`` and ``run_schedule_now``.

Like the memory tools (``knowledge_graph.recall``) they run inside the agent process and
learn WHO is asking from the ``CURRENT_USER_ID`` ContextVar the orchestrator sets for a
turn, so a user's agent only ever sees and changes that user's own tasks. They are only
given to interactive chat turns: never to unattended scheduled runs, sub-agents or
autonomous worker tasks (there ``CURRENT_USER_ID`` is empty and every tool refuses).

A schedule runs unattended with the user's authority, so the tools that change anything
also refuse unless the turn was started by a message the user typed
(``CURRENT_USER_TEXT``), and, like ``remember`` (``knowledge_graph.recall``), they check
that the user's OWN words of this turn express scheduling intent
(:func:`user_text_asks_for_schedule`), so text planted by an injected page or document
cannot create a live schedule:

* ``create_schedule``: grounded -> the task is created enabled; not grounded -> it is
  created PAUSED and the agent is told to say it waits for the user to enable it on the
  Tasks page;
* ``update_schedule`` changing the prompt or timing, or resuming a task, and
  ``run_schedule_now``: refused (ask the user) when not grounded;
* ``delete_schedule``, pausing and renaming are always allowed.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Awaitable, Callable, List, Optional

from langchain_core.tools import BaseTool, StructuredTool

from knowledge_graph.compiler import normalize_for_match
from knowledge_graph.recall import CURRENT_USER_ID, CURRENT_USER_TEXT
from services.scheduled_tasks_protocol import (
    ScheduledTaskService,
    get_scheduled_task_service,
)

logger = logging.getLogger(__name__)

SCHEDULE_TOOL_NAMES = (
    "list_schedules",
    "create_schedule",
    "update_schedule",
    "delete_schedule",
    "run_schedule_now",
)
_UNAVAILABLE = "Error: scheduling is not available in this context."

CREATE_DESCRIPTION = (
    "Create a scheduled task: you will run `prompt` on your own, unattended, at the given "
    "times and the result lands in a new chat in the user's list. Only call it when the "
    "user asks for something to happen later or repeatedly. kind is 'cron' (pass a 5-field "
    "`cron` such as '0 9 * * 1-5'), 'once' (pass `run_at` as an ISO 8601 date-time in "
    "`timezone`) or 'interval' (pass `interval_seconds`, at least 900). `timezone` is an "
    "IANA name (e.g. 'Europe/Madrid'); ask the user when you do not know it. Write the "
    "prompt so it works without this conversation: unattended runs cannot ask questions, "
    "cannot run shell commands and cannot create schedules. Tell the user the schedule you "
    "created (the returned human_schedule and next_run_at). If the result carries a note "
    "saying the task was created paused, pass that on: the user must enable it."
)


_DAYS = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?"
_INTENT = re.compile(
    r"\b(?:remind|reminder|schedul\w*|recurring|repeat\w*|cron|daily|weekly|monthly|hourly|"
    r"nightly|every|each (?:morning|day|night|evening|week|month|hour|weekday)|"
    r"once an? (?:hour|day|week|month)|every ?day|tomorrow|tonight|"
    rf"(?:on|every|each) {_DAYS}s?|in \d+ ?(?:min\w*|hours?|hrs?|days?|weeks?)|"
    r"at \d{1,2}(?::\d{2})? ?(?:am|pm)?|at (?:noon|midnight)|\d{1,2}(?::\d{2})? ?(?:am|pm))\b"
)
_NOT_GROUNDED = (
    "Not done: this request does not come from something the user wrote asking for a "
    "schedule. Ask the user directly whether they want it before trying again."
)
_PAUSED_NOTE = (
    "The task was created PAUSED (enabled=false) because the user's message did not ask "
    "for a schedule. Tell the user it is waiting for them to review and enable it on the "
    "Tasks page; do not try to enable it yourself."
)


def user_text_asks_for_schedule(user_text: Optional[str]) -> bool:
    """True when the user's own typed message of this turn expresses scheduling intent
    (remind, schedule, every/daily/weekly, 'each morning', 'at 9am', recurring ...)."""
    return bool(user_text and _INTENT.search(normalize_for_match(user_text)))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _schedule(
    kind: Optional[str],
    cron: Optional[str],
    run_at: Optional[str],
    interval_seconds: Optional[int],
    timezone: Optional[str],
) -> Optional[dict]:
    if kind is None:
        return None
    out: dict = {"kind": kind, "timezone": timezone or "UTC"}
    if cron is not None:
        out["cron"] = cron
    if run_at is not None:
        out["run_at"] = run_at
    if interval_seconds is not None:
        out["interval_seconds"] = interval_seconds
    return out


def build_schedule_tools(
    service_factory: Callable[[], Optional[ScheduledTaskService]] = get_scheduled_task_service,
) -> List[BaseTool]:
    """The scheduling tools. ``service_factory`` is injectable for tests."""

    def _context(write: bool) -> Optional[tuple]:
        user_id = CURRENT_USER_ID.get()
        service = service_factory()
        if not user_id or service is None:
            return None
        if write and not (CURRENT_USER_TEXT.get() or "").strip():
            return None
        return user_id, service

    def _grounded() -> bool:
        return user_text_asks_for_schedule(CURRENT_USER_TEXT.get())

    async def _run(write: bool, call: Callable[[str, Any], Awaitable[Any]]) -> str:
        ctx = _context(write)
        if ctx is None:
            return _UNAVAILABLE
        try:
            return _json(await call(*ctx))
        except KeyError:
            return "Error: no such scheduled task."
        except ValueError as exc:
            return f"Error: {exc}"
        except Exception as exc:  # never break the turn
            logger.warning("Schedule tool failed: %s", exc, exc_info=True)
            return f"Error: could not complete the request ({type(exc).__name__})."

    async def list_schedules() -> str:
        async def call(user_id, service):
            return {"tasks": await service.list(user_id)}

        return await _run(False, call)

    async def create_schedule(
        name: str,
        prompt: str,
        kind: str,
        cron: Optional[str] = None,
        run_at: Optional[str] = None,
        interval_seconds: Optional[int] = None,
        timezone: str = "UTC",
    ) -> str:
        grounded = _grounded()

        async def call(user_id, service):
            spec = {
                "name": name,
                "prompt": prompt,
                "schedule": _schedule(kind, cron, run_at, interval_seconds, timezone),
                "enabled": grounded,
            }
            out: dict = {"task": await service.create(user_id, spec)}
            if not grounded:
                out["note"] = _PAUSED_NOTE
            return out

        return await _run(True, call)

    async def update_schedule(
        task_id: str,
        name: Optional[str] = None,
        prompt: Optional[str] = None,
        kind: Optional[str] = None,
        cron: Optional[str] = None,
        run_at: Optional[str] = None,
        interval_seconds: Optional[int] = None,
        timezone: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> str:
        if not _grounded() and (
            prompt is not None
            or kind is not None
            or timezone is not None
            or enabled is True
        ):
            return _NOT_GROUNDED if _context(True) else _UNAVAILABLE

        async def call(user_id, service):
            patch = {
                k: v
                for k, v in {
                    "name": name,
                    "prompt": prompt,
                    "enabled": enabled,
                    "schedule": _schedule(kind, cron, run_at, interval_seconds, timezone),
                }.items()
                if v is not None
            }
            if kind is None and timezone is not None:
                patch["timezone"] = timezone
            if not patch:
                raise ValueError("nothing to update")
            return {"task": await service.update(user_id, task_id, patch)}

        return await _run(True, call)

    async def delete_schedule(task_id: str) -> str:
        async def call(user_id, service):
            await service.delete(user_id, task_id)
            return {"ok": True, "task_id": task_id}

        return await _run(True, call)

    async def run_schedule_now(task_id: str) -> str:
        if not _grounded():
            return _NOT_GROUNDED if _context(True) else _UNAVAILABLE

        async def call(user_id, service):
            return {"ok": True, "run_id": await service.run_now(user_id, task_id, trigger="agent")}

        return await _run(True, call)

    return [
        StructuredTool.from_function(
            coroutine=list_schedules,
            name="list_schedules",
            description="List the user's scheduled tasks (id, name, prompt, schedule, next run, last status).",
        ),
        StructuredTool.from_function(
            coroutine=create_schedule, name="create_schedule", description=CREATE_DESCRIPTION
        ),
        StructuredTool.from_function(
            coroutine=update_schedule,
            name="update_schedule",
            description=(
                "Change one of the user's scheduled tasks; pass only what changes. To change "
                "the timing pass kind plus its field (cron / run_at / interval_seconds) and "
                "timezone. enabled=false pauses it, enabled=true resumes it."
            ),
        ),
        StructuredTool.from_function(
            coroutine=delete_schedule,
            name="delete_schedule",
            description="Delete one of the user's scheduled tasks (and its run history). Only when the user asks.",
        ),
        StructuredTool.from_function(
            coroutine=run_schedule_now,
            name="run_schedule_now",
            description="Run one of the user's scheduled tasks right now, in the background.",
        ),
    ]
