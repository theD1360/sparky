"""A research budget for ``/make-plan`` turns.

``/make-plan`` tells the model to research in phases and then call ``save_plan``. A model can still
search on and on, so for a turn that started from the command this middleware counts the tool calls
made before ``save_plan`` (a sub-agent counts as the one ``task`` call). Once the budget is spent,
any other tool call is not run: its result is a short message that asks for ``save_plan`` now. It
never raises, never blocks ``save_plan``, and stops counting after a ``save_plan`` that worked.

The orchestrator sets ``CURRENT_PLAN_RESEARCH`` for the turn (a small mutable dict, so the count is
shared by every call of the turn, a resume after an approval included); with no value (an ordinary
turn, ``/execute-plan``) the middleware does nothing.
"""

from __future__ import annotations

import os
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Dict, Optional

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

BUDGET_ENV = "SPARKY_MAKE_PLAN_RESEARCH_BUDGET"
DEFAULT_BUDGET = 6
SAVE_TOOL = "save_plan"

CURRENT_PLAN_RESEARCH: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "current_plan_research", default=None
)


def research_budget() -> int:
    """Tool calls allowed before ``save_plan`` (env ``SPARKY_MAKE_PLAN_RESEARCH_BUDGET``, default 6;
    a bad value falls back to the default, ``0`` means no research at all)."""
    raw = (os.getenv(BUDGET_ENV) or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_BUDGET
    except ValueError:
        return DEFAULT_BUDGET
    return value if value >= 0 else DEFAULT_BUDGET


def new_turn_state() -> Dict[str, Any]:
    """The state of one ``/make-plan`` turn."""
    return {"limit": research_budget(), "used": 0, "saved": False}


def budget_message(limit: int) -> str:
    return (
        f"Research budget for this plan reached ({limit} tool calls). Call save_plan now with what "
        "you have; note open questions in risks."
    )


def _saved(result: Any) -> bool:
    if getattr(result, "status", None) == "error":
        return False
    content = getattr(result, "content", result)
    return not (isinstance(content, str) and content.lstrip().startswith("Error"))


class PlanResearchBudgetMiddleware(AgentMiddleware):
    """Refuse tool calls past the research budget of a ``/make-plan`` turn."""

    @staticmethod
    def _refusal(request: Any, state: Dict[str, Any]) -> Any:
        """A tool result in place of the call when the budget is spent, else None (the call counts)."""
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") == SAVE_TOOL or state.get("saved"):
            return None
        if state["used"] >= state["limit"]:
            return ToolMessage(
                content=budget_message(state["limit"]),
                name=call.get("name"),
                tool_call_id=call.get("id") or "",
            )
        state["used"] += 1
        return None

    @staticmethod
    def _after(request: Any, state: Dict[str, Any], result: Any) -> None:
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") == SAVE_TOOL and _saved(result):
            state["saved"] = True

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        state = CURRENT_PLAN_RESEARCH.get()
        if state is None:
            return handler(request)
        refused = self._refusal(request, state)
        if refused is not None:
            return refused
        result = handler(request)
        self._after(request, state, result)
        return result

    async def awrap_tool_call(
        self, request: Any, handler: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        state = CURRENT_PLAN_RESEARCH.get()
        if state is None:
            return await handler(request)
        refused = self._refusal(request, state)
        if refused is not None:
            return refused
        result = await handler(request)
        self._after(request, state, result)
        return result
