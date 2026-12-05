"""Scheduled-task tools, written against ``ScheduledTaskService`` (registered at server
startup; with none registered every tool answers ``not_available``)."""

from __future__ import annotations

from typing import Any, Optional

from services.scheduled_tasks_protocol import (
    ScheduledTaskService,
    get_scheduled_task_service,
)

from .tooling import ToolError, mcp_tool, principal

MAX_PROMPT_CHARS = 8_000


def _service() -> ScheduledTaskService:
    service = get_scheduled_task_service()
    if service is None:
        raise ToolError("not_available", "Scheduled tasks are not available on this server")
    return service


async def _call(coro: Any) -> Any:
    try:
        return await coro
    except KeyError:
        raise ToolError("not_found", "Scheduled task not found")
    except ValueError as exc:
        raise ToolError("invalid_argument", str(exc))


@mcp_tool(scope="tasks", read_only=True)
async def list_scheduled_tasks() -> dict[str, Any]:
    """List your scheduled tasks."""
    service = _service()
    return {"tasks": await _call(service.list(principal().user_id))}


@mcp_tool(scope="tasks", open_world=True)
async def create_scheduled_task(
    name: str,
    prompt: str,
    schedule: str,
    timezone: Optional[str] = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """Create a scheduled task: the agent runs `prompt` on `schedule` (a 5-field cron expression, at least 15 minutes apart) as you, unattended."""
    service = _service()
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ToolError("invalid_argument", f"prompt is longer than {MAX_PROMPT_CHARS} characters")
    spec = {"name": name, "prompt": prompt, "schedule": schedule, "enabled": enabled}
    if timezone is not None:
        spec["timezone"] = timezone
    return {"task": await _call(service.create(principal().user_id, spec))}


@mcp_tool(scope="tasks", open_world=True, idempotent=True)
async def update_scheduled_task(
    task_id: str,
    name: Optional[str] = None,
    prompt: Optional[str] = None,
    schedule: Optional[str] = None,
    timezone: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> dict[str, Any]:
    """Change a scheduled task; only the fields you pass are changed."""
    service = _service()
    patch = {
        k: v
        for k, v in {
            "name": name, "prompt": prompt, "schedule": schedule,
            "timezone": timezone, "enabled": enabled,
        }.items()
        if v is not None
    }
    if not patch:
        raise ToolError("invalid_argument", "nothing to update")
    if prompt is not None and len(prompt) > MAX_PROMPT_CHARS:
        raise ToolError("invalid_argument", f"prompt is longer than {MAX_PROMPT_CHARS} characters")
    return {"task": await _call(service.update(principal().user_id, task_id, patch))}


@mcp_tool(scope="tasks", destructive=True)
async def delete_scheduled_task(task_id: str) -> dict[str, Any]:
    """Delete one of your scheduled tasks."""
    service = _service()
    await _call(service.delete(principal().user_id, task_id))
    return {"ok": True, "task_id": task_id}


@mcp_tool(scope="tasks", open_world=True)
async def run_scheduled_task_now(task_id: str) -> dict[str, Any]:
    """Run one of your scheduled tasks right now; returns the run id."""
    service = _service()
    return {"ok": True, "task_id": task_id, "run_id": await _call(service.run_now(principal().user_id, task_id, trigger="mcp"))}


@mcp_tool(scope="tasks", read_only=True)
async def list_scheduled_task_runs(task_id: str, limit: int = 20) -> dict[str, Any]:
    """List the latest runs of one of your scheduled tasks (newest first); each has a status and the chat_id of its result."""
    service = _service()
    limit = max(1, min(int(limit), 100))
    return {"runs": await _call(service.list_runs(principal().user_id, task_id, limit))}
