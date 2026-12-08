"""Write ``write_todos`` progress back to the plan a chat is running.

``/execute-plan`` makes a chat the active chat of a plan and has the model call ``write_todos``
with the plan's steps. The model keeps using ``write_todos`` as it always does; this agent
middleware watches those calls (after the tool ran) and stores step status changes in the
plan's state (``knowledge_graph/plans.py``). A todo is matched to a step by its exact text (or a
leading step id such as ``[s2]``); a todo that matches nothing stays chat-only, a step the model
left out of its list keeps its status, and when every step is completed or skipped the plan is
``done``. Notes about what a step found are not scraped from here: the model records them with the
``note_plan_step`` tool (``knowledge_graph/plan_log.py``), which reuses ``plans.apply_todo_statuses``. It never raises into the agent: a problem is logged and the todo call goes on.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware

logger = logging.getLogger(__name__)

TODO_TOOL = "write_todos"


class PlanSyncMiddleware(AgentMiddleware):
    """After a ``write_todos`` call, sync its list to the chat's active plan (if any)."""

    async def awrap_tool_call(
        self, request: Any, handler: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        result = await handler(request)
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") != TODO_TOOL:
            return result
        try:
            await self._sync(call.get("args") or {})
        except Exception:  # the plan is a side effect: never break the todo call
            logger.warning("plan sync failed", exc_info=True)
        return result

    @staticmethod
    async def _sync(args: Any) -> None:
        from knowledge_graph import plans
        from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID, _default_store

        # an unattended run has no CURRENT_USER_ID (nothing is read or learned for it) but its plan is its owner's
        user_id, thread_id = CURRENT_USER_ID.get() or plans.CURRENT_PLAN_USER.get(), CURRENT_THREAD_ID.get()
        todos = args.get("todos") if isinstance(args, dict) else None
        if not user_id or not thread_id or not todos:
            return
        await plans.sync_todos(_default_store(), user_id, thread_id, todos)
