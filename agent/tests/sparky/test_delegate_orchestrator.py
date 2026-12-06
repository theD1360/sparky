"""The first-message delegate check the orchestrator runs before the first turn."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sparky.agent_orchestrator import AgentOrchestrator

OPENING = "Claude here, working for the owner. A few questions."


class Store:
    def __init__(self):
        self.flag = None
        self.marks = []

    async def chat_speaker(self, thread_id):
        return None if self.flag is None else (self.flag or "a delegate")

    async def mark_chat_delegate(self, thread_id, name, via="opening"):
        self.marks.append((name, via))
        self.flag = name or ""


def _orch(store, existing=None, history=None):
    return SimpleNamespace(
        _get_self_store=lambda: store,
        _thread_id="t1",
        _chat_id="c1",
        _delegate_checked=False,
        provider=SimpleNamespace(get_thread_messages=AsyncMock(return_value=existing or [])),
        message_service=SimpleNamespace(get_history_for_seed=AsyncMock(return_value=history or [])),
    )


async def _speaker(orch, message):
    return await AgentOrchestrator._chat_speaker(orch, message)


async def test_a_new_chat_opening_as_a_delegate_is_flagged_before_the_first_turn():
    store = Store()
    assert await _speaker(_orch(store), OPENING) == "Claude"
    assert store.marks == [("Claude", "opening")]


async def test_a_chat_that_already_has_messages_is_never_flagged_from_a_new_one():
    for orch in (_orch(Store(), existing=["m"]), _orch(Store(), history=[{"role": "user"}])):
        store = orch._get_self_store()
        assert await _speaker(orch, OPENING) is None
        assert store.marks == []


async def test_the_check_runs_once_and_later_messages_cannot_flag_the_chat():
    store = Store()
    orch = _orch(store)
    assert await _speaker(orch, "I prefer tabs over spaces") is None
    assert await _speaker(orch, OPENING) is None
    assert store.marks == []


async def test_a_resumed_turn_without_a_message_only_reads_the_flag():
    store = Store()
    assert await _speaker(_orch(store), None) is None and store.marks == []
    store.flag = "Claude"
    assert await _speaker(_orch(store), None) == "Claude"


async def test_a_store_error_means_no_speaker_and_no_flag():
    class Broken(Store):
        async def chat_speaker(self, thread_id):
            raise RuntimeError("db down")

    assert await _speaker(_orch(Broken()), OPENING) is None
