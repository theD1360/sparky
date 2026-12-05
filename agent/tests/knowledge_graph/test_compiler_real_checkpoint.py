"""GraphCompiler against checkpoints written by the REAL provider path.

The agent graph is run through ``LangChainProvider`` (scripted fake chat model)
and the real ``AsyncPostgresSaver``; the compiler then reads the thread with its
DEFAULT state loader. This is the regression test for the compiler reading
``checkpoint["channel_values"]["messages"]``, which is empty for checkpoints
written by this LangGraph version.
"""

from __future__ import annotations

import os
import uuid
from typing import Any, List
from unittest.mock import patch

import fakeredis
import pytest
from conftest import DIM, unit
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import text

from knowledge_graph.compiler import CompileError, GraphCompiler
from knowledge_graph.schema import GraphDelta
from sparky.providers import LangChainProvider, ProviderConfig

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

TURNS = [
    ("My name is Ada and I like OCaml", "Nice to meet you Ada"),
    ("What is a monad", "A monoid in the category of endofunctors"),
    ("Thanks, now explain lenses", "Lenses focus on part of a structure"),
]


class ScriptedModel(GenericFakeChatModel):
    """Replies with the next scripted answer; never touches the network."""

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=next(self.messages))])

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise NotImplementedError


@pytest.fixture
async def saver(migrated_db_url, monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", migrated_db_url)
    from sparky.checkpointing import close_checkpointer, ensure_checkpointer_ready

    saver = await ensure_checkpointer_ready()
    try:
        yield saver
    finally:
        await close_checkpointer()


@pytest.fixture
async def thread(saver):
    """A real 3-turn thread: (thread_id, [checkpoint id after each turn])."""
    model = ScriptedModel(messages=iter([AIMessage(a) for _, a in TURNS]))
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model", return_value=model
    ):
        provider.initialize_model(None, checkpointer=saver)
    thread_id = f"kg-real-{uuid.uuid4().hex}"
    checkpoint_ids: List[str] = []
    for human, _ in TURNS:
        await provider.send_message(human, thread_id=thread_id)
        checkpoint_ids.append(await provider.get_checkpoint_id(thread_id))
    try:
        yield thread_id, checkpoint_ids
    finally:
        await saver.adelete_thread(thread_id)


def _embedder(texts):
    return [unit(7) for _ in texts]


def _make(store, redis, saver, received):
    async def extractor(text_, mode):
        received.append(text_)
        return GraphDelta.model_validate(
            {
                "domain_nodes": [
                    {
                        "key": "a",
                        "node_type": "concept",
                        "label": "Lenses",
                        "snippet": "s",
                        "source_urls": ["https://example.com/lenses"],
                    }
                ]
            }
        )

    async def no_gaps(a, b):
        return None

    return GraphCompiler(
        store,
        redis_client=redis,
        checkpointer=saver,  # default state loader, real saver
        extractor=extractor,
        gap_hypothesizer=no_gaps,
        embedder=_embedder,
        embedding_dim=DIM,
    )


async def test_channel_values_do_not_hold_messages(saver, thread):
    """Documents WHY the compiler must read state through a graph."""
    thread_id, ids = thread
    tup = await saver.aget_tuple(
        {"configurable": {"thread_id": thread_id, "checkpoint_id": ids[-1]}}
    )
    values = tup.checkpoint["channel_values"]
    # (ModelCallLimitMiddleware keeps a small thread counter in channel_values.)
    assert "messages" not in values, (
        "LangGraph now stores the messages channel inside checkpoint "
        "channel_values. GraphCompiler reads state through a compiled graph "
        "(aget_state), which still works; re-evaluate this assertion, but do "
        "NOT make the compiler depend on raw channel_values."
    )
    assert "messages" in tup.checkpoint["channel_versions"]


async def test_compile_real_thread_end_to_end(store, db_manager, saver, thread):
    thread_id, ids = thread
    redis, received = fakeredis.FakeRedis(), []
    comp = _make(store, redis, saver, received)

    result = await comp.compile(thread_id, ids[-1], user_id="alice")
    assert result["status"] == "compiled", result
    assert len(received) == 1
    for human, ai in TURNS:
        assert human in received[0] and ai in received[0]
    rows = await _rows(db_manager, "SELECT label FROM kg_nodes WHERE label='Lenses'")
    assert len(rows) == 1

    again = await comp.compile(thread_id, ids[-1], user_id="alice")
    assert again == {"status": "skipped", "reason": "already_compiled"}
    assert len(received) == 1


async def test_compile_earlier_checkpoint_sees_only_earlier_turns(store, saver, thread):
    thread_id, ids = thread
    received: List[str] = []
    comp = _make(store, fakeredis.FakeRedis(), saver, received)

    await comp.compile(thread_id, ids[1])
    assert TURNS[0][0] in received[0] and TURNS[1][1] in received[0]
    assert TURNS[2][0] not in received[0] and TURNS[2][1] not in received[0]

    # The cursor now sits at the end of turn 2, so the next checkpoint adds turn 3 only.
    await comp.compile(thread_id, ids[2])
    assert TURNS[2][0] in received[1] and TURNS[0][0] not in received[1]


async def test_missing_checkpoint_raises_and_releases_key(store, saver, thread):
    thread_id, _ = thread
    redis = fakeredis.FakeRedis()
    comp = _make(store, redis, saver, [])
    missing = str(uuid.uuid4())
    with pytest.raises(CompileError):
        await comp.compile(thread_id, missing)
    assert not redis.exists(f"sparky:compiled:{missing}")
    with pytest.raises(CompileError):
        await comp.compile(f"no-such-{uuid.uuid4().hex}", missing)


async def _rows(db_manager, sql):
    async with db_manager.get_session() as s:
        return [dict(r) for r in (await s.execute(text(sql))).mappings().all()]


async def test_backfill_reads_the_latest_real_checkpoint(store, saver, thread):
    from knowledge_graph.backfill import _latest_checkpoint

    thread_id, checkpoint_ids = thread
    comp = _make(store, fakeredis.FakeRedis(), saver, [])
    checkpoint_id, messages = await _latest_checkpoint(comp, thread_id)
    assert checkpoint_id == checkpoint_ids[-1]
    assert [m.type for m in messages].count("human") == len(TURNS)
    assert await _latest_checkpoint(comp, f"kg-real-missing-{uuid.uuid4().hex}") is None
