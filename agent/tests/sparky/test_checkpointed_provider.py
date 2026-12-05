"""LangChainProvider keeps conversation state in LangGraph checkpoints."""

from __future__ import annotations

import asyncio
from typing import Any, List, Optional
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from sparky.providers import LangChainProvider, ProviderConfig


class RecordingModel(GenericFakeChatModel):
    """Records every model request; replies from a script, else echoes the user."""

    calls: List[List[Any]] = Field(default_factory=list)
    script: Optional[Any] = None
    delay: float = 0.0

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls.append(list(messages))
        await asyncio.sleep(self.delay)
        reply = next(self.script, None) if self.script is not None else None
        if reply is None:
            last_human = [m for m in messages if isinstance(m, HumanMessage)][-1]
            reply = AIMessage(content=f"echo:{last_human.content}")
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise NotImplementedError


def _system_text(request_messages: List[Any]) -> str:
    return "\n".join(
        m.text for m in request_messages if type(m).__name__ == "SystemMessage"
    )


def _human_texts(request_messages: List[Any]) -> List[str]:
    return [m.text for m in request_messages if isinstance(m, HumanMessage)]


def make_provider(model: RecordingModel, saver=None, tools=None):
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model", return_value=model
    ):
        provider.initialize_model(
            tools, checkpointer=saver if saver is not None else InMemorySaver()
        )
    return provider


@pytest.mark.asyncio
async def test_second_turn_sees_first_turn_on_same_thread():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model)

    await provider.send_message("first", thread_id="t1")
    await provider.send_message("second", thread_id="t1")

    assert _human_texts(model.calls[0]) == ["first"]
    assert _human_texts(model.calls[1]) == ["first", "second"]
    # The previous AI reply is replayed too.
    assert any(
        isinstance(m, AIMessage) and m.text == "echo:first" for m in model.calls[1]
    )


@pytest.mark.asyncio
async def test_other_thread_does_not_see_history():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model)

    await provider.send_message("alpha", thread_id="t1")
    await provider.send_message("beta", thread_id="t2")

    assert _human_texts(model.calls[1]) == ["beta"]


@pytest.mark.asyncio
async def test_system_context_reaches_model_but_is_not_checkpointed():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model)

    await provider.send_message("hi", thread_id="t1", system_context="CTX-ONE")
    await provider.send_message("again", thread_id="t1", system_context="CTX-TWO")
    await provider.send_message("plain", thread_id="t1")

    assert "CTX-ONE" in _system_text(model.calls[0])
    sys2 = _system_text(model.calls[1])
    assert "CTX-TWO" in sys2 and "CTX-ONE" not in sys2
    assert "CTX" not in _system_text(model.calls[2])

    stored = await provider.get_thread_messages("t1")
    assert all("CTX" not in str(m.content) for m in stored)


@pytest.mark.asyncio
async def test_concurrent_threads_do_not_leak_system_context():
    model = RecordingModel(messages=iter([]), delay=0.05)
    provider = make_provider(model)

    await asyncio.gather(
        provider.send_message("from-a", thread_id="A", system_context="CONTEXT-A"),
        provider.send_message("from-b", thread_id="B", system_context="CONTEXT-B"),
    )

    by_user = {}
    for call in model.calls:
        by_user[_human_texts(call)[-1]] = _system_text(call)
    assert "CONTEXT-A" in by_user["from-a"] and "CONTEXT-B" not in by_user["from-a"]
    assert "CONTEXT-B" in by_user["from-b"] and "CONTEXT-A" not in by_user["from-b"]


@tool
def lookup(term: str) -> str:
    """Look a term up."""
    return f"found:{term}"


@pytest.mark.asyncio
async def test_usage_metadata_is_summed_over_the_turn():
    script = iter(
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "lookup", "args": {"term": "x"}, "id": "c1"}],
                usage_metadata={
                    "input_tokens": 10,
                    "output_tokens": 2,
                    "total_tokens": 12,
                },
            ),
            AIMessage(
                content="done",
                usage_metadata={
                    "input_tokens": 20,
                    "output_tokens": 3,
                    "total_tokens": 23,
                },
            ),
        ]
    )
    provider = make_provider(
        RecordingModel(messages=iter([]), script=script), tools=[lookup]
    )

    response = await provider.send_message("go", thread_id="t1")

    assert response.content == "done"
    assert response.tool_calls == []
    assert response.usage_metadata == {
        "input_tokens": 30,
        "output_tokens": 5,
        "total_tokens": 35,
    }
    assert provider.extract_token_usage(response) == response.usage_metadata
    kinds = [type(m).__name__ for m in response.new_messages]
    assert kinds == ["AIMessage", "ToolMessage", "AIMessage"]
    assert response.compacted is False


@pytest.mark.asyncio
async def test_usage_is_none_when_the_model_reports_none():
    provider = make_provider(RecordingModel(messages=iter([])))
    response = await provider.send_message("hi", thread_id="t1")
    assert response.usage_metadata is None


@pytest.mark.asyncio
async def test_seed_messages_are_used_once():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model)
    seed = [HumanMessage(content="old question"), AIMessage(content="old answer")]

    await provider.send_message("new", thread_id="t1", seed_messages=seed)
    # A caller that wrongly seeds again must not duplicate the history.
    await provider.send_message(
        "newer",
        thread_id="t1",
        seed_messages=[HumanMessage(content="old question")],
    )

    assert _human_texts(model.calls[0]) == ["old question", "new"]
    assert _human_texts(model.calls[1]) == ["old question", "new", "newer"]


@pytest.mark.asyncio
async def test_compaction_is_detected_when_earlier_messages_disappear():
    provider = make_provider(RecordingModel(messages=iter([])))
    await provider.send_message("one", thread_id="t1")

    # Pretend the state held a message that the turn removed (what a summarising
    # middleware does): its id is in the "before" snapshot but not in the result.
    real = provider.get_thread_messages

    async def with_extra(thread_id):
        return [HumanMessage(content="old", id="removed-by-turn")] + await real(
            thread_id
        )

    provider.get_thread_messages = with_extra
    response = await provider.send_message("two", thread_id="t1")
    assert response.compacted is True

    provider.get_thread_messages = real
    assert (await provider.send_message("three", thread_id="t1")).compacted is False


@pytest.mark.asyncio
async def test_checkpoint_id_changes_per_turn():
    provider = make_provider(RecordingModel(messages=iter([])))
    assert await provider.get_checkpoint_id("t1") is None
    await provider.send_message("one", thread_id="t1")
    first = await provider.get_checkpoint_id("t1")
    await provider.send_message("two", thread_id="t1")
    second = await provider.get_checkpoint_id("t1")
    assert first and second and first != second


@pytest.mark.asyncio
async def test_send_message_requires_a_checkpointer():
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=RecordingModel(messages=iter([])),
    ):
        provider.initialize_model(None)
    with pytest.raises(ValueError, match="checkpointer"):
        await provider.send_message("hi", thread_id="t1")


def test_researcher_subagent_gets_only_web_tools():
    @tool
    def web_search(q: str) -> str:
        """Search the web."""
        return q

    @tool
    def fetch_page(url: str) -> str:
        """Fetch a page."""
        return url

    @tool
    def delete_everything(x: str) -> str:
        """Dangerous."""
        return x

    specs = LangChainProvider._resolve_subagents(
        None, [web_search, fetch_page, delete_everything]
    )
    by_name = {s["name"]: s for s in specs}
    # The default general-purpose sub-agent is declared explicitly (so it can be
    # stripped of the memory tools) next to the researcher.
    assert set(by_name) == {"general-purpose", "researcher"}
    assert [t.name for t in by_name["researcher"]["tools"]] == [
        "web_search",
        "fetch_page",
    ]

    # The registered sub-agent carries the safety rules about fetched content.
    from sparky.context_assembler import SAFETY_DIRECTIVES

    assert SAFETY_DIRECTIVES in by_name["researcher"]["system_prompt"]
    assert "untrusted" in by_name["researcher"]["system_prompt"]

    # No web tools: the researcher would inherit every tool, so it is not registered.
    only = LangChainProvider._resolve_subagents(None, [delete_everything])
    assert [s["name"] for s in only] == ["general-purpose"]


def test_turn_context_is_prepended_to_an_existing_system_prompt():
    from langchain.agents.middleware.types import ModelRequest
    from langchain_core.messages import SystemMessage

    from sparky.providers.langchain_provider import (
        _TURN_SYSTEM_CONTEXT,
        TurnContextMiddleware,
    )

    request = ModelRequest(
        model=RecordingModel(messages=iter([])),
        messages=[HumanMessage(content="hi")],
        system_message=SystemMessage(content="DEEPAGENT-BASE"),
    )
    token = _TURN_SYSTEM_CONTEXT.set("TURN-CTX")
    try:
        out = TurnContextMiddleware._with_context(request)
    finally:
        _TURN_SYSTEM_CONTEXT.reset(token)
    assert out.system_message.text == "TURN-CTX\n\nDEEPAGENT-BASE"
    # Without a turn context the request is untouched.
    assert TurnContextMiddleware._with_context(request) is request


class FailOnceModel(RecordingModel):
    """Raises on the first model call, then behaves like RecordingModel."""

    failures: int = 1

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.failures > 0:
            self.failures -= 1
            self.calls.append(list(messages))
            raise RuntimeError("provider exploded")
        return await super()._agenerate(messages, stop, run_manager, **kwargs)


@pytest.mark.asyncio
async def test_failed_turn_leaves_the_thread_empty_and_the_next_turn_is_clean():
    model = FailOnceModel(messages=iter([]))
    provider = make_provider(model)

    with pytest.raises(RuntimeError, match="provider exploded"):
        await provider.send_message("bad input", thread_id="t1")
    assert await provider.get_thread_messages("t1") == []

    response = await provider.send_message("good input", thread_id="t1")
    assert response.content == "echo:good input"
    assert _human_texts(model.calls[-1]) == ["good input"]  # no trace of "bad input"
    assert [m.text for m in await provider.get_thread_messages("t1")] == [
        "good input",
        "echo:good input",
    ]


@pytest.mark.asyncio
async def test_failed_turn_keeps_earlier_turns_and_removes_only_its_own_messages():
    model = FailOnceModel(messages=iter([]), failures=0)
    provider = make_provider(model)
    await provider.send_message("one", thread_id="t1")

    model.failures = 1
    with pytest.raises(RuntimeError):
        await provider.send_message("two", thread_id="t1")
    assert [m.text for m in await provider.get_thread_messages("t1")] == [
        "one",
        "echo:one",
    ]


@pytest.mark.asyncio
async def test_cancelled_turn_is_rolled_back_too():
    model = RecordingModel(messages=iter([]), delay=5)
    provider = make_provider(model)
    task = asyncio.create_task(provider.send_message("slow", thread_id="t1"))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await provider.get_thread_messages("t1") == []


@pytest.mark.asyncio
async def test_turn_response_carries_checkpoint_ids_captured_around_the_invoke():
    provider = make_provider(RecordingModel(messages=iter([])))
    first = await provider.send_message("one", thread_id="t1")
    assert first.checkpoint_id_before is None and first.checkpoint_id

    second = await provider.send_message("two", thread_id="t1")
    assert second.checkpoint_id_before == first.checkpoint_id
    assert second.checkpoint_id != first.checkpoint_id
    assert second.checkpoint_id == await provider.get_checkpoint_id("t1")


@pytest.mark.asyncio
async def test_rebuild_without_checkpointer_keeps_checkpointer_and_subagents():
    model = RecordingModel(messages=iter([]))
    saver = InMemorySaver()
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    custom = [{"name": "helper", "description": "d", "system_prompt": "p"}]
    with patch(
        "sparky.providers.langchain_provider.create_chat_model", return_value=model
    ):
        provider.initialize_model(None, checkpointer=saver, subagents=custom)
        provider.initialize_model([lookup])  # e.g. a tool reload

    assert provider._checkpointer is saver
    assert provider._subagent_specs == custom
    await provider.send_message("still works", thread_id="t1")
    assert [m.text for m in await provider.get_thread_messages("t1")][0] == (
        "still works"
    )
