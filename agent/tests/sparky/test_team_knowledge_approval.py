"""note_team_knowledge / update_team_knowledge / delete_team_knowledge go through the human approval
gate, like delete_document: the turn pauses BEFORE anything is written, the card shows the team and
the note, approving writes, rejecting writes nothing, and a run nobody can approve writes nothing."""

from __future__ import annotations

import uuid

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from test_approval_gates import assert_valid_history, build_gated, call, shell_model, workspace  # noqa: F401
from test_orchestrator_real_provider import settle, toolchain_with

from knowledge_graph.recall import CURRENT_RESEARCH_TURN, CURRENT_SELF_WRITES_OK, build_memory_tools
from sparky.agent_runtime import NO_APPROVER_MESSAGE, build_approval_gates

NOTE = uuid.uuid4()


@pytest.fixture(autouse=True)
def _no_database_lookup(monkeypatch):
    """The update/delete card looks the note up in the database; these tests have none."""
    monkeypatch.setattr("knowledge_graph.team_tools._lookup_note", lambda note_id, user_id: None)


class Store:
    def __init__(self):
        self.created, self.updated, self.deleted = [], [], []

    async def chat_delegate(self, thread_id):
        return None

    async def threads_tainted(self, ids):
        return False

    async def team_by_ref(self, user_id, ref):
        return {"id": "t1", "name": "Eng"} if ref == "Eng" else None

    async def team_note_rights(self, user_id, team_id):
        return {"member": True, "write": True}

    async def create_team_note(self, team_id, author, title, body, vec, sources=None):
        self.created.append((team_id, title, body))
        return NOTE

    async def get_team_note(self, note_id, user_id):
        return {"id": NOTE, "team_id": "t1", "team_name": "Eng", "label": "Old", "summary": "old text"}

    async def update_team_note(self, *a, **k):
        self.updated.append(a)
        return True

    async def delete_team_note(self, team_id, note_id):
        self.deleted.append(note_id)
        return True


def save_call(call_id="s1"):
    return call("note_team_knowledge", {"team": "Eng", "title": "Freeze", "text": "Friday at noon"}, call_id)


async def gated(monkeypatch, store, *script):
    monkeypatch.setattr("knowledge_graph.recall._default_store", lambda: store)
    # the agent's own memory tools use the default embedder; CI has no embedding API key
    monkeypatch.setattr("knowledge_graph.recall._default_embedder", lambda: (lambda q: [0.1]))
    return await build_gated(
        monkeypatch, model=shell_model(*script), every=0,
        toolchain=toolchain_with(build_memory_tools(store=store, embedder=lambda q: [0.1])),
    )


@pytest.mark.asyncio
async def test_the_turn_pauses_before_the_note_is_saved_and_the_card_shows_it(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, save_call(), AIMessage(content="saved"))
    assert await bot.send_message("save the freeze date for the Eng team") == ""
    action = bot.pending_interrupt["actions"][0]
    assert action["name"] == "note_team_knowledge"
    desc = action["description"]
    assert "Save a note for the team: Eng" in desc and "Title: Freeze" in desc and "Text: Friday at noon" in desc
    assert "Every current member" in desc
    assert store.created == []


@pytest.mark.asyncio
async def test_approve_saves_and_reject_writes_nothing(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, save_call(), AIMessage(content="done"))
    await bot.send_message("save it for the team")
    assert store.created == []
    await bot.resume_approval([{"type": "approve"}])
    await settle(bot)
    assert store.created == [("t1", "Freeze", "Friday at noon")]
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))

    store2 = Store()
    bot, _, _, _ = await gated(monkeypatch, store2, save_call(), AIMessage(content="ok, not saved"))
    await bot.send_message("save it for the team")
    await bot.resume_approval([{"type": "reject", "message": "no"}])
    assert store2.created == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert tool.status == "error" and "no" in tool.content


@pytest.mark.asyncio
@pytest.mark.parametrize("name,args,attr", [
    ("update_team_knowledge", {"note_id": str(NOTE), "text": "new"}, "updated"),
    ("delete_team_knowledge", {"note_id": str(NOTE)}, "deleted"),
])
async def test_update_and_delete_pause_first_and_write_nothing_until_approved(monkeypatch, workspace, name, args, attr):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, call(name, args, "w1"), AIMessage(content="ok"))
    await bot.send_message("change the team note")
    assert bot.pending_interrupt["actions"][0]["name"] == name and getattr(store, attr) == []
    await bot.resume_approval([{"type": "reject", "message": "no"}])
    assert getattr(store, attr) == []


@pytest.mark.asyncio
async def test_without_an_approver_nothing_is_written(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, save_call(), AIMessage(content="could not"))
    bot.interactive_approvals = False
    assert await bot.send_message("save it for the team") == "could not"
    assert store.created == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert NO_APPROVER_MESSAGE in tool.content


def test_the_gates_follow_the_live_tool_list_and_only_ask_where_the_user_can_answer():
    names = ["note_team_knowledge", "update_team_knowledge", "delete_team_knowledge"]
    gates = build_approval_gates("shell", names, origins={})
    assert all(gates[n]["allowed_decisions"] == ["approve", "reject"] for n in names)
    assert "note_team_knowledge" not in build_approval_gates("shell", ["search_documents"], origins={})
    when = gates["note_team_knowledge"]["when"]
    t = CURRENT_SELF_WRITES_OK.set(True)
    try:
        assert when(None) is True
        r = CURRENT_RESEARCH_TURN.set(True)
        assert when(None) is False
        CURRENT_RESEARCH_TURN.reset(r)
    finally:
        CURRENT_SELF_WRITES_OK.reset(t)
    assert when(None) is False
