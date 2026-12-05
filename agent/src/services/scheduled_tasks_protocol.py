"""Contract between the MCP scheduled-task tools and a scheduled-task implementation.

The tools in ``servers/chat/mcp/tools_tasks.py`` are written against ``ScheduledTaskService``.
Until a feature registers an implementation with ``register_scheduled_task_service`` they
answer ``not_available``.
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
        """Create a task from ``spec`` (``name``, ``prompt``, ``schedule``, optional
        ``timezone``, ``enabled``); returns the stored task."""
        ...

    async def update(self, user_id: str, task_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Apply the keys present in ``patch``; returns the stored task."""
        ...

    async def delete(self, user_id: str, task_id: str) -> None:
        """Delete a task."""
        ...

    async def run_now(self, user_id: str, task_id: str) -> str:
        """Start a task immediately; returns the run id."""
        ...


_service: Optional[ScheduledTaskService] = None


def register_scheduled_task_service(service: Optional[ScheduledTaskService]) -> None:
    """Register (or with ``None`` unregister) the implementation."""
    global _service
    _service = service


def get_scheduled_task_service() -> Optional[ScheduledTaskService]:
    """The registered implementation, or ``None`` (no scheduled-task feature installed)."""
    return _service
