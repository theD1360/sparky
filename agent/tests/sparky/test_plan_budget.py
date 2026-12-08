"""The /make-plan research budget: the middleware, the rendered instruction and a real Deep Agent run."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, List
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from knowledge_graph import plans, recall
from sparky import plan_budget
from sparky.plan_budget import PlanResearchBudgetMiddleware, budget_message
from sparky.plan_commands import make_plan_message
from sparky.providers import LangChainProvider, ProviderConfig


def _req(name: str, i: int = 1):
    return SimpleNamespace(tool_call={"name": name, "args": {}, "id": f"c{i}"})


class _Handler:
    def __init__(self, save_result: str = "Saved the plan"):
        self.ran: List[str] = []
        self.save_result = save_result

    async def __call__(self, request):
        name = request.tool_call["name"]
        self.ran.append(name)
        text = self.save_result if name == "save_plan" else "ok"
        return ToolMessage(content=text, name=name, tool_call_id=request.tool_call["id"])


@pytest.fixture
def turn(monkeypatch):
    monkeypatch.delenv(plan_budget.BUDGET_ENV, raising=False)
    state = plan_budget.new_turn_state()
    token = plan_budget.CURRENT_PLAN_RESEARCH.set(state)
    yield state
    plan_budget.CURRENT_PLAN_RESEARCH.reset(token)


async def _go(mw, handler, name, i=1):
    return await mw.awrap_tool_call(_req(name, i), handler)


@pytest.mark.asyncio
async def test_counts_then_refuses_past_the_budget(turn):
    mw, h = PlanResearchBudgetMiddleware(), _Handler()
    for i in range(6):
        assert (await _go(mw, h, "search_documents", i)).content == "ok"
    refused = await _go(mw, h, "search_documents", 7)
    assert refused.content == budget_message(6)
    assert "Call save_plan now" in refused.content and "risks" in refused.content
    assert refused.tool_call_id == "c7"
    assert len(h.ran) == 6  # the refused call never ran
    assert turn["used"] == 6


@pytest.mark.asyncio
async def test_save_plan_is_never_blocked_and_ends_the_budget(turn):
    mw, h = PlanResearchBudgetMiddleware(), _Handler()
    for i in range(6):
        await _go(mw, h, "glob", i)
    assert (await _go(mw, h, "save_plan")).content == "Saved the plan"
    for i in range(20):  # unlimited afterwards
        assert (await _go(mw, h, "search_documents", i)).content == "ok"


@pytest.mark.asyncio
async def test_a_failed_save_does_not_end_the_budget(turn):
    mw, h = PlanResearchBudgetMiddleware(), _Handler(save_result="Error: the goal must be 1 to 2000 characters")
    for i in range(6):
        await _go(mw, h, "glob", i)
    await _go(mw, h, "save_plan")
    assert (await _go(mw, h, "glob", 9)).content == budget_message(6)


@pytest.mark.asyncio
async def test_a_turn_without_the_flag_is_untouched():
    assert plan_budget.CURRENT_PLAN_RESEARCH.get() is None
    mw, h = PlanResearchBudgetMiddleware(), _Handler()
    for i in range(30):
        assert (await _go(mw, h, "glob", i)).content == "ok"


@pytest.mark.asyncio
async def test_env_override(monkeypatch):
    monkeypatch.setenv(plan_budget.BUDGET_ENV, "2")
    token = plan_budget.CURRENT_PLAN_RESEARCH.set(plan_budget.new_turn_state())
    try:
        mw, h = PlanResearchBudgetMiddleware(), _Handler()
        await _go(mw, h, "a", 1)
        await _go(mw, h, "b", 2)
        assert (await _go(mw, h, "c", 3)).content == budget_message(2)
    finally:
        plan_budget.CURRENT_PLAN_RESEARCH.reset(token)


def test_budget_value_parsing(monkeypatch):
    for raw, want in (("", 6), ("x", 6), ("-3", 6), ("0", 0), ("9", 9)):
        monkeypatch.setenv(plan_budget.BUDGET_ENV, raw)
        assert plan_budget.research_budget() == want


def test_the_instruction_has_the_phases_and_the_budget(monkeypatch):
    monkeypatch.delenv(plan_budget.BUDGET_ENV, raising=False)
    text = make_plan_message("move the blog")
    for word in ("Discovery", "Validation", "Drafting", "document catalog", "reworded", "not to research", "risks"):
        assert word in text
    assert "at most 6 research tool calls" in text and "move the blog" in text
    monkeypatch.setenv(plan_budget.BUDGET_ENV, "3")
    assert "at most 3 research tool calls" in make_plan_message("x")


def test_the_provider_adds_the_middleware():
    from sparky.providers.langchain_provider import planning_middleware

    assert not any(isinstance(m, PlanResearchBudgetMiddleware) for m in planning_middleware())


class _Model(GenericFakeChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any):
        return self


def _call(name: str, args: dict, i: int) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}])


@pytest.mark.asyncio
async def test_a_real_agent_that_keeps_searching_gets_the_message_then_saves(monkeypatch):
    monkeypatch.setenv(plan_budget.BUDGET_ENV, "2")
    # save_plan is one of the memory tools, which the provider only builds when Postgres is
    # configured; CI runs without a database (storage is stubbed below)
    monkeypatch.setenv("SPARKY_DB_URL", "postgresql://u:p@localhost:1/none")
    msgs = [_call("ls", {"path": "/"}, i) for i in range(4)]
    msgs.append(_call("save_plan", {"title": "t", "goal": "g", "steps": ["a"]}, 9))
    msgs.append(AIMessage(content="done"))
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    saved: List[str] = []

    async def fake_save_plan(title, *args, **kwargs):  # the real tool, with the storage stubbed
        saved.append(title)
        return "Saved the plan"

    monkeypatch.setattr(plans, "save_plan", fake_save_plan)
    monkeypatch.setattr("database.embeddings.EmbeddingManager.get_instance", lambda: SimpleNamespace(embed_batch=None))
    monkeypatch.setattr(recall, "_default_store", lambda: object())

    async def not_delegate(*a, **k):
        return False

    monkeypatch.setattr(recall, "_is_delegate_chat", not_delegate)
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_Model(messages=iter(msgs)),
    ):
        provider.initialize_model(checkpointer=InMemorySaver())
    token = plan_budget.CURRENT_PLAN_RESEARCH.set(plan_budget.new_turn_state())
    try:
        response = await provider.send_message("go", thread_id="t-1")
    finally:
        plan_budget.CURRENT_PLAN_RESEARCH.reset(token)
    assert response.content == "done"
    history = (await provider.agent.aget_state({"configurable": {"thread_id": "t-1"}})).values["messages"]
    results = [m for m in history if isinstance(m, ToolMessage)]
    refused = [m for m in results if m.content == budget_message(2)]
    assert len(refused) == 2  # ls #3 and #4
    assert saved == ["t"]



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text,flag",
    [
        ("/make-plan move the blog", True),
        ("/make_plan move the blog", True),
        ("/make-plan", False),  # usage message: nothing to plan
    ],
)
async def test_only_a_make_plan_command_sets_the_flag(text, flag):
    from sparky.middleware.base import MessageContext
    from sparky.middleware.message_middlewares import CommandPromptMiddleware

    async def nxt(ctx):
        return ctx

    ctx = await CommandPromptMiddleware()(MessageContext(message=text, bot_instance=None), nxt)
    assert ctx.make_plan is flag
