"""Contract between the MCP scheduled-task tools and a scheduled-task implementation.

The tools in ``servers/chat/mcp/tools_tasks.py`` are written against ``ScheduledTaskService``.
Until an implementation is registered with ``register_scheduled_task_service`` they answer
``not_available``. ``PostgresScheduledTaskService`` (``services/scheduled_task_service.py``)
is registered at chat-server and worker startup.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@runtime_checkable
class ScheduledTaskService(Protocol):
    """Scheduled tasks of one user. Every method gets the owner's ``user_id`` first and
    must only ever touch that user's tasks (raise ``KeyError`` for an unknown or foreign id)."""

    async def list(self, user_id: str) -> List[Dict[str, Any]]:
        """The user's scheduled tasks."""
        ...

    async def create(self, user_id: str, spec: Dict[str, Any]) -> Dict[str, Any]:
        """Create a task from ``spec`` (``name``, ``prompt``, ``schedule`` (a cron string or
        ``{kind, cron|run_at|interval_seconds, timezone}``), optional ``timezone``,
        ``enabled``, ``model``, ``chat_mode``); returns the stored task."""
        ...

    async def update(self, user_id: str, task_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Apply the keys present in ``patch``; returns the stored task."""
        ...

    async def delete(self, user_id: str, task_id: str) -> None:
        """Delete a task."""
        ...

    async def run_now(self, user_id: str, task_id: str, trigger: str = "manual") -> str:
        """Start a task immediately (``trigger``: manual | mcp | agent); returns the run id."""
        ...

    async def list_runs(
        self, user_id: str, task_id: str, limit: int = 20, before: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Newest-first runs of one task (``before``: a run id or ISO timestamp)."""
        ...


_service: Optional[ScheduledTaskService] = None


def register_scheduled_task_service(service: Optional[ScheduledTaskService]) -> None:
    """Register (or with ``None`` unregister) the implementation."""
    global _service
    _service = service


def get_scheduled_task_service() -> Optional[ScheduledTaskService]:
    """The registered implementation, or ``None`` (no scheduled-task feature installed)."""
    return _service
