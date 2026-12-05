"""Scheduled tasks API (JWT, scoped to the calling user; a foreign id is a 404).

See agent/docs/core/scheduled_tasks.md. Resource events: ``scheduled_task`` and
``scheduled_task_run`` (no content in the frames).
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from middleware.auth_middleware import get_current_user
from pydantic import BaseModel, Field

from services.scheduled_task_service import ConflictError, PostgresScheduledTaskService

router = APIRouter(prefix="/api", tags=["scheduled-tasks"])


class ScheduleSpec(BaseModel):
    kind: Literal["cron", "once", "interval"]
    cron: Optional[str] = None
    run_at: Optional[str] = None
    interval_seconds: Optional[int] = None
    timezone: str = "UTC"


class TaskSpec(BaseModel):
    name: str
    prompt: str
    schedule: ScheduleSpec
    enabled: bool = True
    model: Optional[str] = None
    chat_mode: Literal["fresh", "continue"] = "fresh"


class TaskPatch(BaseModel):
    name: Optional[str] = None
    prompt: Optional[str] = None
    schedule: Optional[ScheduleSpec] = None
    enabled: Optional[bool] = None
    model: Optional[str] = None
    chat_mode: Optional[Literal["fresh", "continue"]] = None


class PreviewRequest(BaseModel):
    schedule: ScheduleSpec


class RunResponse(BaseModel):
    run_id: str


def _service() -> PostgresScheduledTaskService:
    return PostgresScheduledTaskService()


async def _guard(coro: Any) -> Any:
    try:
        return await coro
    except KeyError:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _dump(model: BaseModel) -> Dict[str, Any]:
    return model.model_dump(exclude_none=True)


@router.get("/scheduled-tasks")
async def list_tasks(current_user=Depends(get_current_user)) -> Dict[str, Any]:
    return {"tasks": await _service().list(current_user.id)}


@router.post("/scheduled-tasks", status_code=201)
async def create_task(body: TaskSpec, current_user=Depends(get_current_user)) -> Dict[str, Any]:
    spec = body.model_dump()
    spec["schedule"] = _dump(body.schedule)
    return await _guard(_service().create(current_user.id, spec))


@router.post("/scheduled-tasks/preview")
async def preview_schedule(
    body: PreviewRequest, current_user=Depends(get_current_user)
) -> Dict[str, Any]:
    """Next 3 runs and a description of an unsaved schedule (for the custom-cron editor)."""
    return await _guard(_service().preview(current_user.id, _dump(body.schedule)))


@router.get("/scheduled-task-runs")
async def run_feed(
    status: Optional[str] = None,
    limit: int = Query(20, ge=1, le=200),
    before: Optional[str] = None,
    current_user=Depends(get_current_user),
) -> Dict[str, List[Dict[str, Any]]]:
    """Latest runs across all of the user's tasks (newest first)."""
    return {
        "runs": await _guard(
            _service().list_run_feed(current_user.id, status, limit, before)
        )
    }


@router.get("/scheduled-tasks/{task_id}")
async def get_task(task_id: str, current_user=Depends(get_current_user)) -> Dict[str, Any]:
    return await _guard(_service().get(current_user.id, task_id))


@router.patch("/scheduled-tasks/{task_id}")
async def update_task(
    task_id: str, body: TaskPatch, current_user=Depends(get_current_user)
) -> Dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    if body.schedule is not None:
        patch["schedule"] = _dump(body.schedule)
    elif "schedule" in patch:
        del patch["schedule"]
    return await _guard(_service().update(current_user.id, task_id, patch))


@router.delete("/scheduled-tasks/{task_id}")
async def delete_task(task_id: str, current_user=Depends(get_current_user)) -> Dict[str, bool]:
    await _guard(_service().delete(current_user.id, task_id))
    return {"ok": True}


@router.post("/scheduled-tasks/{task_id}/run", status_code=202, response_model=RunResponse)
async def run_task(task_id: str, current_user=Depends(get_current_user)) -> Dict[str, str]:
    return {"run_id": await _guard(_service().run_now(current_user.id, task_id, "manual"))}


@router.post("/scheduled-tasks/{task_id}/pause")
async def pause_task(task_id: str, current_user=Depends(get_current_user)) -> Dict[str, Any]:
    return await _guard(_service().update(current_user.id, task_id, {"enabled": False}))


@router.post("/scheduled-tasks/{task_id}/resume")
async def resume_task(task_id: str, current_user=Depends(get_current_user)) -> Dict[str, Any]:
    return await _guard(_service().update(current_user.id, task_id, {"enabled": True}))


@router.get("/scheduled-tasks/{task_id}/runs")
async def list_task_runs(
    task_id: str,
    limit: int = Query(20, ge=1, le=200),
    before: Optional[str] = None,
    current_user=Depends(get_current_user),
) -> Dict[str, List[Dict[str, Any]]]:
    return {
        "runs": await _guard(_service().list_runs(current_user.id, task_id, limit, before))
    }
