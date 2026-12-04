"""Real PostgreSQL round trip: conversation state survives a "server restart"."""

from __future__ import annotations

import os
import uuid
from unittest.mock import patch
from urllib.parse import urlparse

import pytest
from langchain_core.messages import HumanMessage
from test_checkpointed_provider import RecordingModel, _human_texts

from sparky.providers import LangChainProvider, ProviderConfig

TEST_DB_URL = os.getenv("SPARKY_TEST_DB_URL", "")
_db_name = urlparse(TEST_DB_URL).path.lstrip("/")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_DB_URL or "test" not in _db_name,
        reason="needs SPARKY_TEST_DB_URL pointing at a database whose name contains 'test'",
    ),
]


def _provider(model: RecordingModel, saver) -> LangChainProvider:
    provider = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    with patch(
        "sparky.providers.langchain_provider.create_chat_model", return_value=model
    ):
        provider.initialize_model(None, checkpointer=saver)
    return provider


@pytest.mark.asyncio
async def test_state_survives_a_new_provider_instance(monkeypatch):
    from sparky.checkpointing import close_checkpointer, ensure_checkpointer_ready

    monkeypatch.setenv("SPARKY_DB_URL", TEST_DB_URL)
    thread_id = f"fg-test-{uuid.uuid4()}"
    saver = await ensure_checkpointer_ready()
    try:
        first_model = RecordingModel(messages=iter([]))
        first = _provider(first_model, saver)
        await first.send_message("turn one", thread_id=thread_id, system_context="CTX")
        await first.send_message("turn two", thread_id=thread_id)
        assert _human_texts(first_model.calls[1]) == ["turn one", "turn two"]

        # "Restart": a brand new provider/agent, nothing in memory.
        second_model = RecordingModel(messages=iter([]))
        second = _provider(second_model, await ensure_checkpointer_ready())
        await second.send_message("turn three", thread_id=thread_id)

        assert _human_texts(second_model.calls[0]) == [
            "turn one",
            "turn two",
            "turn three",
        ]
        stored = await second.get_thread_messages(thread_id)
        assert all(
            "CTX" not in str(m.content) for m in stored
        )  # context never persisted
        assert [m.text for m in stored if isinstance(m, HumanMessage)] == [
            "turn one",
            "turn two",
            "turn three",
        ]

        # A different thread stays isolated.
        await second.send_message("other", thread_id=f"{thread_id}-b")
        assert _human_texts(second_model.calls[1]) == ["other"]

        checkpoint_id = await second.get_checkpoint_id(thread_id)
        assert checkpoint_id
        tup = await saver.aget_tuple(
            {"configurable": {"thread_id": thread_id, "checkpoint_id": checkpoint_id}}
        )
        assert tup is not None
        assert tup.config["configurable"]["checkpoint_id"] == checkpoint_id
        # The id also resolves through the graph, to exactly the stored messages.
        at_checkpoint = await second.agent.aget_state(
            {"configurable": {"thread_id": thread_id, "checkpoint_id": checkpoint_id}}
        )
        assert len(at_checkpoint.values["messages"]) == len(stored)
    finally:
        await close_checkpointer()
