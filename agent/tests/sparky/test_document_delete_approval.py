"""delete_document goes through the human approval gate (Deep Agents human-in-the-loop).

Real AgentOrchestrator + LangChainProvider + Deep Agents graph (scripted fake model), the real
``delete_document`` tool over an in-memory store: the turn pauses BEFORE anything is deleted, the
approval card shows the document, its kind, collection and the reason, approving deletes it,
rejecting keeps it, and a run nobody can approve is refused without a prompt."""

from __future__ import annotations

import uuid

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from test_approval_gates import assert_valid_history, build_gated, call, shell_model, workspace  # noqa: F401
from test_orchestrator_real_provider import settle, toolchain_with

from knowledge_graph.recall import (
    CURRENT_RESEARCH_TURN,
    CURRENT_SELF_WRITES_OK,
    build_memory_tools,
    document_delete_allowed,
)
from sparky.agent_runtime import (
    NO_APPROVER_MESSAGE,
    build_all_interrupt_on,
    build_approval_gates,
)
from sparky.turn_notes import CURRENT_SPEAKER

DOC = uuid.uuid4()
COLL = uuid.uuid4()


class Store:
    """The slice of KGStore the three document tools use."""

    def __init__(self, delegate=False):
        self.docs = {
            DOC: {
                "id": DOC, "filename": "msa.md", "chunks": 2, "chars": 40, "uploaded_at": "2026-12-01T00:00:00",
                "source": "uploaded", "reviewed": None, "kept": None, "collection_id": COLL,
                "chat_ids": [], "kind": None, "plan_status": None, "bytes": 40, "doc_hash": None,
            }
        }
        self.deleted = []
        self.delegate = delegate

    async def list_documents(self, user_id, **kw):
        return [d for d in self.docs.values()] if user_id == "alice" else []

    async def list_collections(self, user_id, **kw):
        return [{"id": COLL, "name": "Contracts", "documents": 1}] if user_id == "alice" else []

    async def get_document(self, user_id, doc_id):
        return self.docs.get(doc_id) if user_id == "alice" else None

    async def delete_document(self, user_id, doc_id):
        if user_id != "alice" or doc_id not in self.docs:
            return False
        self.deleted.append(doc_id)
        del self.docs[doc_id]
        return True

    async def chat_delegate(self, thread_id):
        return self.delegate


def delete_call(call_id="d1", **over):
    args = {"document": "msa.md", "reason": "superseded by the new contract", "kind": "document",
            "collection": "Contracts", **over}
    return call("delete_document", args, call_id)


async def gated(monkeypatch, store, *script):
    # the provider adds Sparky's own memory tools (replacing any of the same name): they read
    # the store from here
    monkeypatch.setattr("knowledge_graph.recall._default_store", lambda: store)
    return await build_gated(
        monkeypatch, model=shell_model(*script), every=0,
        toolchain=toolchain_with(build_memory_tools(store=store, embedder=lambda q: [0.1])),
    )


@pytest.mark.asyncio
async def test_the_turn_pauses_before_anything_is_deleted_and_the_card_shows_the_details(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="deleted"))
    assert await bot.send_message("delete the old contract") == ""
    action = bot.pending_interrupt["actions"][0]
    assert action["name"] == "delete_document"
    assert action["args"]["document"] == "msa.md"
    desc = action["description"]
    assert "Delete document: msa.md" in desc and "Kind: document" in desc
    assert "Collection: Contracts" in desc and "Reason: superseded by the new contract" in desc
    assert "its stored file" in desc
    assert store.deleted == [] and DOC in store.docs


@pytest.mark.asyncio
async def test_approve_deletes_and_the_agent_reports_it(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="it is gone"))
    await bot.send_message("delete the old contract")
    assert store.deleted == []
    assert await bot.resume_approval([{"type": "approve"}]) == "it is gone"
    await settle(bot)
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert store.deleted == [DOC]
    assert tool.content.startswith("Deleted 'msa.md' (document, Contracts)")
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


@pytest.mark.asyncio
async def test_reject_keeps_the_document(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="left it alone"))
    await bot.send_message("delete the old contract")
    assert await bot.resume_approval([{"type": "reject", "message": "no, keep it"}]) == "left it alone"
    assert store.deleted == [] and DOC in store.docs
    tools = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)]
    assert tools[-1].status == "error" and "no, keep it" in tools[-1].content
    assert_valid_history(await bot.provider.get_thread_messages("chat-1"))


@pytest.mark.asyncio
async def test_a_kind_or_collection_the_card_got_wrong_deletes_nothing_even_when_approved(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(
        monkeypatch, store, delete_call(collection="Elsewhere"), AIMessage(content="mismatch")
    )
    await bot.send_message("delete it")
    await bot.resume_approval([{"type": "approve"}])
    assert store.deleted == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert "Nothing was deleted" in tool.content


@pytest.mark.asyncio
async def test_listing_and_reading_are_not_gated(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(
        monkeypatch, store, call("list_documents", {}, "l1"), call("get_document", {"document": "msa.md"}, "g1"),
        AIMessage(content="here they are"),
    )
    assert await bot.send_message("what documents do I have") == "here they are"
    assert bot.pending_interrupt is None


@pytest.mark.asyncio
async def test_without_an_approver_the_request_is_rejected_and_nothing_is_deleted(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="could not"))
    bot.interactive_approvals = False  # an MCP / unattended-style caller that cannot show a card
    assert await bot.send_message("delete it") == "could not"
    assert store.deleted == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert NO_APPROVER_MESSAGE in tool.content


@pytest.mark.asyncio
async def test_an_mcp_sourced_turn_is_refused_by_the_tool_without_a_prompt(monkeypatch, workspace):
    store = Store()
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="refused"))
    assert await bot.send_message("delete it", source={"kind": "mcp"}) == "refused"
    assert bot.pending_interrupt is None and store.deleted == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert "needs the user's approval in a live chat" in tool.content


@pytest.mark.asyncio
async def test_a_delegate_chat_is_refused(monkeypatch, workspace):
    store = Store(delegate=True)
    bot, _, _, _ = await gated(monkeypatch, store, delete_call(), AIMessage(content="no"))
    await bot.send_message("delete it")
    if bot.pending_interrupt:  # the speaker flag may not be set yet: the tool still refuses
        await bot.resume_approval([{"type": "approve"}])
    assert store.deleted == []
    tool = [m for m in await bot.provider.get_thread_messages("chat-1") if isinstance(m, ToolMessage)][-1]
    assert "delegate" in tool.content and "Nothing was deleted" in tool.content


# -- the gate and the tool lists ---------------------------------------------------------------


def test_the_gate_is_built_from_the_live_tool_list_and_offers_approve_or_reject():
    gates = build_approval_gates("shell", ["delete_document", "search_documents"], origins={})
    cfg = gates["delete_document"]
    assert cfg["allowed_decisions"] == ["approve", "reject"]
    assert "delete_document" not in build_approval_gates("shell", ["search_documents"], origins={})
    assert "delete_document" in build_all_interrupt_on("filesystem", False, ["delete_document"])
    assert "delete_document" in build_all_interrupt_on("shell", True, ["delete_document"])


def test_the_gate_only_asks_where_the_user_can_answer():
    when = build_approval_gates("shell", ["delete_document"], origins={})["delete_document"]["when"]
    t = CURRENT_SELF_WRITES_OK.set(True)
    try:
        assert when(None) is True and document_delete_allowed() is True
        r = CURRENT_RESEARCH_TURN.set(True)
        assert when(None) is False
        CURRENT_RESEARCH_TURN.reset(r)
        s = CURRENT_SPEAKER.set("Sam")
        assert when(None) is False  # a delegate typing
        CURRENT_SPEAKER.reset(s)
    finally:
        CURRENT_SELF_WRITES_OK.reset(t)
    assert when(None) is False  # not a live attended turn (the default)


def test_the_description_shows_every_argument_in_full():
    from knowledge_graph.document_tools import approval_description

    text = approval_description({"name": "delete_document", "args": {"document": "x" * 500, "reason": "because\nreasons"}})
    assert "x" * 500 in text and "Reason: because reasons" in text and "Kind:" not in text
    assert "(none given)" in approval_description({"args": {}})


def test_unattended_runs_are_not_offered_delete_document_and_sub_agents_never():
    from sparky.providers.langchain_provider import LangChainProvider

    assert "delete_document" in {t.name for t in build_memory_tools()}
    assert "delete_document" not in {t.name for t in build_memory_tools(manage_documents=False)}
    assert {"list_documents", "get_document"} <= {t.name for t in build_memory_tools(manage_documents=False)}
    specs = LangChainProvider._resolve_subagents(None, build_memory_tools())
    for spec in specs:
        got = {t.name for t in spec.get("tools") or []}
        assert "delete_document" not in got
        # only general-purpose may read the user's documents (see test_subagent_read_access)
        assert (spec["name"] == "general-purpose") == ({"list_documents", "get_document"} <= got)
