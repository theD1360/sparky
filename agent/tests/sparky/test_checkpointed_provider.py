"""LangChainProvider keeps conversation state in LangGraph checkpoints."""

from __future__ import annotations

import asyncio
from typing import Any, List, Optional
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from sparky.providers import LangChainProvider, ProviderConfig
from sparky.turn_notes import CURRENT_TURN, TurnControl, is_turn_note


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


def _kinds(messages):
    return [(type(m).__name__, str(m.content)[:60]) for m in messages]


@pytest.mark.asyncio
async def test_failed_turn_keeps_the_question_and_leaves_a_safe_note():
    model = FailOnceModel(messages=iter([]))
    provider = make_provider(model)

    with pytest.raises(RuntimeError, match="provider exploded"):
        await provider.send_message("bad input", thread_id="t1")
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage"]
    assert stored[0].content == "bad input"
    assert stored[1].content == (
        "[This turn failed with an error before I replied: RuntimeError: provider exploded.]"
    )
    assert is_turn_note(stored[1])

    # The next turn sees the question, the note, and the new question, in order.
    response = await provider.send_message("good input", thread_id="t1")
    assert response.content == "echo:good input"
    assert _human_texts(model.calls[-1]) == ["bad input", "good input"]
    assert [m.text for m in await provider.get_thread_messages("t1")] == [
        "bad input",
        "[This turn failed with an error before I replied: RuntimeError: provider exploded.]",
        "good input",
        "echo:good input",
    ]


@pytest.mark.asyncio
async def test_error_note_has_one_line_and_no_secrets():
    class Boom(FailOnceModel):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            raise RuntimeError(
                "401 from https://u:hunter2@api.example.com/v1?api_key=SECRETVALUE123\n"
                "Authorization: Bearer abcdefghijklmnop1234\nTraceback (most recent call last):\n"
                + "x" * 500
            )

    provider = make_provider(Boom(messages=iter([])))
    with pytest.raises(RuntimeError):
        await provider.send_message("q", thread_id="t1")
    note = (await provider.get_thread_messages("t1"))[-1].content
    assert "\n" not in note and len(note) < 260
    for secret in ("hunter2", "SECRETVALUE123", "abcdefghijklmnop1234"):
        assert secret not in note
    assert note.startswith("[This turn failed with an error before I replied: RuntimeError:")
    assert note.endswith(".]")


@pytest.mark.asyncio
async def test_failed_turn_keeps_earlier_turns_and_drops_only_its_partials():
    model = FailOnceModel(messages=iter([]), failures=0)
    provider = make_provider(model)
    await provider.send_message("one", thread_id="t1")

    model.failures = 1
    with pytest.raises(RuntimeError):
        await provider.send_message("two", thread_id="t1")
    stored = await provider.get_thread_messages("t1")
    assert [m.text for m in stored[:3]] == ["one", "echo:one", "two"]
    assert is_turn_note(stored[3]) and len(stored) == 4


async def _cancel_with(provider, text, reason, delay=0.2):
    async def turn():
        CURRENT_TURN.set(control)
        return await provider.send_message(text, thread_id="t1")

    control = TurnControl()
    task = asyncio.create_task(turn())
    await asyncio.sleep(delay)
    control.reason = reason
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason,clause",
    [
        ("superseded", "the user sent a new message"),
        ("stopped", "the user pressed stop"),
        ("shutdown", "the server was shutting down"),
        ("timeout", "it ran longer than the time limit"),
        (None, "no reason was recorded"),
    ],
)
async def test_cancelled_turn_keeps_the_question_and_notes_why(reason, clause):
    model = RecordingModel(messages=iter([]), delay=5)
    provider = make_provider(model)
    await _cancel_with(provider, "slow", reason)

    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage"]
    assert stored[0].content == "slow"
    assert stored[1].content == f"[This turn was cancelled before I replied: {clause}.]"
    assert is_turn_note(stored[1]) and not is_turn_note(stored[0])


@pytest.mark.asyncio
async def test_superseded_turn_keeps_both_questions_and_one_note_in_valid_order():
    slow = RecordingModel(messages=iter([]), delay=5)
    provider = make_provider(slow)
    await _cancel_with(provider, "first", "superseded")
    slow.delay = 0
    response = await provider.send_message("second", thread_id="t1")

    assert response.content == "echo:second"
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == [
        "HumanMessage", "AIMessage", "HumanMessage", "AIMessage",
    ]
    assert stored[0].content == "first" and stored[2].content == "second"
    assert is_turn_note(stored[1]) and sum(is_turn_note(m) for m in stored) == 1
    # What the model saw alternates and carries the note.
    seen = slow.calls[-1]
    assert [type(m).__name__ for m in seen if type(m).__name__ != "SystemMessage"] == [
        "HumanMessage", "AIMessage", "HumanMessage",
    ]
    assert "[This turn was cancelled before I replied" in seen[-2].text


@pytest.mark.asyncio
async def test_cancel_after_a_tool_call_drops_the_partial_tool_messages():
    started = asyncio.Event()

    @tool
    async def hang(term: str) -> str:
        """Never returns."""
        started.set()
        await asyncio.sleep(30)
        return term

    script = iter(
        [AIMessage(content="", tool_calls=[{"name": "hang", "args": {"term": "x"}, "id": "c1"}])]
    )
    model = RecordingModel(messages=iter([]), script=script)
    provider = make_provider(model, tools=[hang])
    control = TurnControl()

    async def turn():
        CURRENT_TURN.set(control)
        return await provider.send_message("use the tool", thread_id="t1")

    task = asyncio.create_task(turn())
    await asyncio.wait_for(started.wait(), 5)
    control.reason = "stopped"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage"]
    assert not stored[1].tool_calls  # no tool call left without a result
    assert "pressed stop" in stored[1].content

    follow = await provider.send_message("what happened?", thread_id="t1")
    assert follow.content == "echo:what happened?"


@pytest.mark.asyncio
async def test_a_killed_server_leaves_a_checkpoint_that_the_next_turn_repairs():
    """Constructed checkpoint: the model asked for a tool and the process died."""
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model, tools=[lookup])
    config = {"configurable": {"thread_id": "t1"}}
    await provider.send_message("earlier", thread_id="t1")
    await provider.agent.aupdate_state(
        config,
        {
            "messages": [
                HumanMessage(content="killed question", id="h-killed"),
                AIMessage(
                    content="",
                    id="a-killed",
                    tool_calls=[{"name": "lookup", "args": {"term": "x"}, "id": "dangling"}],
                ),
            ]
        },
        as_node="model",
    )
    before = await provider.get_thread_messages("t1")
    assert isinstance(before[-1], AIMessage) and before[-1].tool_calls

    response = await provider.send_message("are you there?", thread_id="t1")

    assert response.content == "echo:are you there?"
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == [
        "HumanMessage", "AIMessage",  # earlier
        "HumanMessage", "AIMessage",  # killed question + restart note
        "HumanMessage", "AIMessage",  # new turn
    ]
    assert stored[2].content == "killed question"
    assert stored[3].content == "[This turn was interrupted by a server restart before I replied.]"
    assert is_turn_note(stored[3]) and not any(m.tool_calls for m in stored if isinstance(m, AIMessage))
    # The model was never shown the dangling call.
    assert not any(getattr(m, "tool_calls", None) for m in model.calls[-1])


@pytest.mark.asyncio
async def test_a_healthy_thread_is_not_repaired():
    provider = make_provider(RecordingModel(messages=iter([])), tools=[lookup])
    await provider.send_message("one", thread_id="t1")
    assert await provider.repair_interrupted_thread("t1") is False
    assert not any(is_turn_note(m) for m in await provider.get_thread_messages("t1"))


@pytest.mark.asyncio
async def test_a_turn_that_never_reached_the_graph_still_leaves_question_and_note():
    provider = make_provider(RecordingModel(messages=iter([])))
    await provider.record_unstarted_turn("t1", "lost question", asyncio.CancelledError())
    stored = await provider.get_thread_messages("t1")
    assert [(type(m).__name__, m.content) for m in stored] == [
        ("HumanMessage", "lost question"),
        ("AIMessage", "[This turn was cancelled before I replied: no reason was recorded.]"),
    ]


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


# -- a failure caused by the message itself must not poison the thread -----------------


def _http_error(cls_name: str, status: int, text: str):
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "https://api.example.com/v1/messages")
    response = httpx2.Response(status, request=request)
    return getattr(anthropic, cls_name)(text, response=response, body=None)


class PoisonedModel(RecordingModel):
    """Raises ``error()`` whenever a user message contains the word POISON."""

    error: Any = None

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if any("POISON" in m.text for m in messages if isinstance(m, HumanMessage)):
            self.calls.append(list(messages))
            raise self.error()
        return await super()._agenerate(messages, stop, run_manager, **kwargs)


INPUT_ERRORS = [
    lambda: _http_error("BadRequestError", 400, "prompt is too long: 250000 tokens > 200000 maximum"),
    lambda: _http_error("UnprocessableEntityError", 422, "invalid image data"),
    lambda: _http_error("RequestTooLargeError", 413, "Request exceeds the maximum allowed size"),
    lambda: _http_error("BadRequestError", 400, "Output blocked by content policy"),
]
KEEP_ERRORS = [
    lambda: _http_error("InternalServerError", 500, "upstream error"),
    lambda: _http_error("RateLimitError", 429, "rate limited"),
    lambda: _http_error("BadRequestError", 400, "Your credit balance is too low to access the API"),
    lambda: TimeoutError("read timed out"),
    lambda: ConnectionError("connection reset"),
    lambda: RuntimeError("tool crashed"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("make_error", INPUT_ERRORS)
async def test_a_message_the_provider_rejects_is_not_kept_and_the_thread_goes_on(make_error):
    model = PoisonedModel(messages=iter([]), error=make_error)
    provider = make_provider(model)
    await provider.send_message("hello", thread_id="t1")

    with pytest.raises(Exception):
        await provider.send_message("POISON message", thread_id="t1")

    stored = await provider.get_thread_messages("t1")
    assert [m.text for m in stored][:2] == ["hello", "echo:hello"]
    assert len(stored) == 3 and is_turn_note(stored[2])
    assert stored[2].text.startswith(
        "[The user's previous message could not be processed and was not kept: "
    )
    assert "\n" not in stored[2].text and "POISON message" not in stored[2].text
    assert not any("POISON" in m.text for m in stored if isinstance(m, HumanMessage))

    # The thread accepts a different message and the model never sees the poisoned one.
    response = await provider.send_message("something else", thread_id="t1")
    assert response.content == "echo:something else"
    assert _human_texts(model.calls[-1]) == ["hello", "something else"]


@pytest.mark.asyncio
@pytest.mark.parametrize("make_error", KEEP_ERRORS)
async def test_transient_and_tool_failures_keep_the_message(make_error):
    model = PoisonedModel(messages=iter([]), error=make_error)
    provider = make_provider(model)
    with pytest.raises(Exception):
        await provider.send_message("POISON but fine", thread_id="t1")
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage"]
    assert stored[0].text == "POISON but fine"
    assert stored[1].text.startswith("[This turn failed with an error before I replied:")


@pytest.mark.asyncio
async def test_the_same_failure_twice_in_a_row_removes_the_messages_so_the_thread_cannot_get_stuck():
    model = PoisonedModel(messages=iter([]), error=lambda: RuntimeError("something odd"))
    provider = make_provider(model)
    await provider.send_message("hello", thread_id="t1")
    with pytest.raises(RuntimeError):
        await provider.send_message("POISON one", thread_id="t1")  # unclear cause: kept
    assert "POISON one" in [m.text for m in await provider.get_thread_messages("t1")]
    with pytest.raises(RuntimeError):
        await provider.send_message("POISON two", thread_id="t1")  # same signature: now removed

    stored = await provider.get_thread_messages("t1")
    assert not any("POISON" in m.text for m in stored if isinstance(m, HumanMessage))
    assert [m.text for m in stored][:2] == ["hello", "echo:hello"]
    assert sum(is_turn_note(m) for m in stored) == 1

    response = await provider.send_message("a new topic", thread_id="t1")
    assert response.content == "echo:a new topic"
    assert _human_texts(model.calls[-1]) == ["hello", "a new topic"]


@pytest.mark.parametrize(
    "error,expected",
    [
        (_http_error("BadRequestError", 400, "messages: text content blocks must be non-empty"), True),
        (_http_error("BadRequestError", 400, "tool_use ids were found without tool_result"), False),
        (_http_error("AuthenticationError", 401, "invalid x-api-key"), False),
        (_http_error("OverloadedError", 529, "Overloaded"), False),
        (ValueError("Invalid image: could not decode the attachment"), True),
        (KeyError("x"), False),
    ],
)
def test_failure_classification(error, expected):
    from sparky.turn_notes import is_input_caused

    assert is_input_caused(error) is expected


def test_failure_classification_of_langchain_and_google_errors():
    from google.genai import errors as genai_errors
    from langchain_core.exceptions import ContextOverflowError, ModelRateLimitError

    from sparky.turn_notes import is_input_caused

    assert is_input_caused(genai_errors.ClientError(400, {"error": {"message": "bad"}})) is True
    assert is_input_caused(genai_errors.ClientError(429, {"error": {"message": "quota"}})) is False
    assert is_input_caused(genai_errors.ServerError(503, {"error": {"message": "down"}})) is False
    assert is_input_caused(ContextOverflowError("too long")) is True
    assert is_input_caused(ModelRateLimitError("slow down")) is False


# -- side effects stay in the agent's memory ------------------------------------------


@pytest.mark.asyncio
async def test_cancel_after_a_completed_tool_call_keeps_that_call_and_its_result():
    started = asyncio.Event()

    @tool
    async def hang(term: str) -> str:
        """Never returns."""
        started.set()
        await asyncio.sleep(30)
        return term

    script = iter(
        [
            AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"term": "a"}, "id": "c1"}]),
            AIMessage(content="working", tool_calls=[{"name": "hang", "args": {"term": "b"}, "id": "c2"}]),
        ]
    )
    model = RecordingModel(messages=iter([]), script=script)
    provider = make_provider(model, tools=[lookup, hang])
    control = TurnControl()

    async def turn():
        CURRENT_TURN.set(control)
        return await provider.send_message("do two things", thread_id="t1")

    task = asyncio.create_task(turn())
    await asyncio.wait_for(started.wait(), 5)
    control.reason = "stopped"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]
    assert stored[1].tool_calls[0]["id"] == "c1" and stored[2].content == "found:a"
    assert stored[3].text == (
        "[This turn was cancelled after running some tools and before I replied: "
        "the user pressed stop. The completed tool calls above did happen.]"
    )
    assert is_turn_note(stored[3]) and not stored[3].tool_calls

    follow = await provider.send_message("what did you do?", thread_id="t1")
    assert follow.content == "echo:what did you do?"
    seen = model.calls[-1]
    answered = {m.tool_call_id for m in seen if isinstance(m, ToolMessage)}
    assert all(c["id"] in answered for m in seen for c in getattr(m, "tool_calls", None) or [])


def _ai_with_calls(ids, text=""):
    return AIMessage(
        content=text,
        id="ai-" + "-".join(ids),
        tool_calls=[{"name": "lookup", "args": {"term": i}, "id": i} for i in ids],
    )


def test_salvage_rewrites_an_ai_message_with_some_calls_done_to_the_done_ones():
    ai = _ai_with_calls(["c1", "c2"])
    done = ToolMessage(content="r1", tool_call_id="c1", id="t1")
    kept, dropped, ran = LangChainProvider._salvage(
        [ai, done, AIMessage(content="partial reply that never finished", id="p")]
    )
    assert [type(m).__name__ for m in kept] == ["AIMessage", "ToolMessage"]
    assert [c["id"] for c in kept[0].tool_calls] == ["c1"] and kept[0].id == ai.id
    assert [m.id for m in dropped] == ["p"] and ran is True  # the rewritten original is replaced, not removed
    # the original message is untouched
    assert [c["id"] for c in ai.tool_calls] == ["c1", "c2"]


def test_salvage_rewrites_provider_format_tool_blocks_too():
    ai = AIMessage(
        content=[
            {"type": "text", "text": "x"},
            {"type": "tool_use", "id": "c1", "name": "lookup", "input": {}},
            {"type": "tool_use", "id": "c2", "name": "lookup", "input": {}},
        ],
        id="ai",
        tool_calls=[
            {"name": "lookup", "args": {}, "id": "c1"},
            {"name": "lookup", "args": {}, "id": "c2"},
        ],
        additional_kwargs={"tool_calls": [{"id": "c1"}, {"id": "c2"}]},
    )
    kept, _, _ = LangChainProvider._salvage([ai, ToolMessage(content="r", tool_call_id="c2", id="t")])
    assert [b["id"] for b in kept[0].content if b["type"] == "tool_use"] == ["c2"]
    assert kept[0].additional_kwargs["tool_calls"] == [{"id": "c2"}]


def test_salvage_drops_an_ai_message_with_no_completed_call_and_stray_results():
    kept, dropped, ran = LangChainProvider._salvage(
        [_ai_with_calls(["c1"]), ToolMessage(content="orphan", tool_call_id="zzz", id="o")]
    )
    assert kept == [] and len(dropped) == 2 and ran is False


@pytest.mark.asyncio
async def test_a_partly_completed_step_is_closed_with_a_valid_provider_history():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model, tools=[lookup])
    config = {"configurable": {"thread_id": "t1"}}
    await provider.agent.aupdate_state(
        config,
        {
            "messages": [
                HumanMessage(content="two lookups", id="h1"),
                _ai_with_calls(["c1", "c2"]),
                ToolMessage(content="found:c1", tool_call_id="c1", id="t1"),
            ]
        },
        as_node="tools",
    )
    async with provider._thread_lock("t1"):
        await provider._close_turn(
            "t1", lambda ran: "note ran=%s" % ran, human_id="h1", as_node="tools"
        )
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]
    assert [c["id"] for c in stored[1].tool_calls] == ["c1"]
    assert stored[3].text == "note ran=True"
    response = await provider.send_message("go on", thread_id="t1")
    assert response.content == "echo:go on"


# -- summarisation during a turn --------------------------------------------------------


@pytest.mark.asyncio
async def test_what_the_turn_added_is_decided_by_position_not_by_message_ids():
    """A summarisation replaced old messages (new ids) while the turn ran: the summary and
    everything before the turn's user message must survive the clean-up."""
    from unittest.mock import AsyncMock

    from langchain_core.messages import RemoveMessage

    provider = make_provider(RecordingModel(messages=iter([])), tools=[lookup])
    summary = HumanMessage(content="[summary of the earlier conversation]", id="summary-new")
    kept_recent = AIMessage(content="recent reply", id="r1")
    inp = HumanMessage(content="the question", id="in1")
    ai1 = _ai_with_calls(["c1"])
    tool1 = ToolMessage(content="found:c1", tool_call_id="c1", id="t1")
    dangling = _ai_with_calls(["c2"])
    # Checkpoint now: the old ids of the turn's "before" set are gone.
    thread = [summary, kept_recent, inp, ai1, tool1, dangling]
    provider.get_thread_messages = AsyncMock(return_value=thread)
    provider.agent.aupdate_state = AsyncMock()

    await provider._close_turn("t1", lambda ran: "note", human_id="in1")

    (_, update), _kw = provider.agent.aupdate_state.await_args
    removed = [m.id for m in update["messages"] if isinstance(m, RemoveMessage)]
    assert removed == [dangling.id]
    assert "summary-new" not in removed and "r1" not in removed and "in1" not in removed


@pytest.mark.asyncio
async def test_a_failed_resume_note_is_redacted_single_line_and_marked():
    provider = make_provider(RecordingModel(messages=iter([])), tools=[lookup])
    config = {"configurable": {"thread_id": "t1"}}
    await provider.agent.aupdate_state(
        config,
        {
            "messages": [
                HumanMessage(content="run it", id="h1"),
                _ai_with_calls(["c1"]),
                ToolMessage(content="ok", tool_call_id="c1", id="t1"),
            ]
        },
        as_node="tools",
    )
    boom = RuntimeError("failed\nTraceback...\nAuthorization: Bearer abcdefghijklmnop1234 api_key=SECRET1234567")
    await provider._finish_failed_resume("t1", set(), 0, boom, approved=True)
    note = (await provider.get_thread_messages("t1"))[-1]
    assert is_turn_note(note)
    assert "\n" not in note.text and "SECRET1234567" not in note.text and "abcdefghijklmnop1234" not in note.text
    assert note.text.startswith("[This turn failed with an error after running some tools")


# -- repair only touches the tail --------------------------------------------------------


@pytest.mark.asyncio
async def test_repair_leaves_later_healthy_turns_alone_when_an_old_turn_has_a_dangling_call():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model, tools=[lookup])
    config = {"configurable": {"thread_id": "t1"}}
    await provider.agent.aupdate_state(
        config,
        {
            "messages": [
                HumanMessage(content="old question", id="h1"),
                _ai_with_calls(["old"]),  # dangling, but followed by healthy turns
                HumanMessage(content="later question", id="h2"),
                AIMessage(content="later answer", id="a2"),
            ]
        },
        as_node="model",
    )
    before = [m.id for m in await provider.get_thread_messages("t1")]

    assert await provider.repair_interrupted_thread("t1") is False

    assert [m.id for m in await provider.get_thread_messages("t1")] == before


@pytest.mark.asyncio
async def test_repair_closes_the_tail_and_keeps_completed_calls_and_older_turns():
    model = RecordingModel(messages=iter([]))
    provider = make_provider(model, tools=[lookup])
    await provider.send_message("earlier", thread_id="t1")
    config = {"configurable": {"thread_id": "t1"}}
    await provider.agent.aupdate_state(
        config,
        {
            "messages": [
                HumanMessage(content="killed question", id="hk"),
                _ai_with_calls(["done1"]),
                ToolMessage(content="found:done1", tool_call_id="done1", id="tk1"),
                _ai_with_calls(["lost"]),
            ]
        },
        as_node="model",
    )
    assert await provider.repair_interrupted_thread("t1") is True
    stored = await provider.get_thread_messages("t1")
    assert [type(m).__name__ for m in stored] == [
        "HumanMessage", "AIMessage",  # earlier turn, untouched
        "HumanMessage", "AIMessage", "ToolMessage", "AIMessage",
    ]
    assert stored[0].text == "earlier" and stored[1].text == "echo:earlier"
    assert stored[5].text == (
        "[This turn was interrupted by a server restart after running some tools and before "
        "I replied. The completed tool calls above did happen.]"
    )
    assert await provider.repair_interrupted_thread("t1") is False  # now healthy


@pytest.mark.asyncio
async def test_a_deleted_chat_leaves_no_note_in_its_checkpoint():
    model = RecordingModel(messages=iter([]), delay=5)
    provider = make_provider(model)
    await _cancel_with(provider, "slow", "chat_deleted")
    stored = await provider.get_thread_messages("t1")
    assert not any(is_turn_note(m) for m in stored)
    assert not any(isinstance(m, AIMessage) for m in stored)
