"""The ``general-purpose`` sub-agent can read the user's documents and knowledge, read-only.

Unit: the exact tool set (read tools in, every writing tool out, ``researcher`` unchanged).
Real graphs (scripted fake model, real ``task`` tool, real memory tools over an in-memory
store): the sub-agent acts for the chat's owner only (ContextVars reach it, also with
concurrent sub-agents and concurrent chats), sees what the main agent in that chat would see
(``<chat>:task:<n>`` threads follow their chat), gets the usual "no user" text without a user,
and its use marks the parent chat's turn as not local (clean-chat / self-model taint).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict, List

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from pydantic import Field
from test_approval_gates import workspace  # noqa: F401
from test_checkpointed_provider import RecordingModel
from test_orchestrator_real_provider import build, new_model, toolchain_with

from knowledge_graph.recall import (
    SUBAGENT_READ_TOOL_NAMES,
    build_memory_tools,
)
from sparky.providers.langchain_provider import (
    GENERAL_PURPOSE_DESCRIPTION,
    LangChainProvider,
)

READ = {"search_documents", "list_documents", "get_document", "search_knowledge", "get_knowledge_node"}
WRITE = {
    "save_document", "save_plan", "update_plan_text", "note_plan_step", "draft_skill", "delete_document", "remember",
    "forget_memory", "note_finding", "reflect", "list_self_model", "link_views", "outside_view",
    "grounding_report", "list_schedules", "create_schedule", "update_schedule", "delete_schedule",
    "run_schedule_now",
}


@tool
def web_search(q: str) -> str:
    """Search the web."""
    return q


@tool
def write_file(path: str) -> str:
    """Write a file."""
    return path


# -- the tool set ---------------------------------------------------------------------


def _all_tools():
    from services.schedule_tools import build_schedule_tools

    return [web_search, write_file, *build_memory_tools(), *build_schedule_tools()]


def test_the_read_tool_names_are_exactly_the_intended_five():
    assert set(SUBAGENT_READ_TOOL_NAMES) == READ


def test_general_purpose_gets_the_five_read_tools_and_no_writing_tool():
    offered = _all_tools()
    assert WRITE <= {t.name for t in offered}  # the writing tools exist, so their absence means something
    specs = {s["name"]: s for s in LangChainProvider._resolve_subagents(None, offered)}
    general = {t.name for t in specs["general-purpose"]["tools"]}
    assert general == {"web_search", "write_file", *READ}
    assert not general & WRITE
    # the researcher (reads untrusted pages) keeps web tools only
    assert {t.name for t in specs["researcher"]["tools"]} == {"web_search"}


def test_a_caller_supplied_general_purpose_spec_gets_the_read_tools_but_other_specs_do_not():
    offered = _all_tools()
    by_name = {t.name: t for t in offered}
    specs = LangChainProvider._resolve_subagents(
        [
            {"name": "general-purpose", "description": "d", "system_prompt": "p", "tools": [web_search, by_name["remember"]]},
            {"name": "helper", "description": "d", "system_prompt": "p"},
            {"name": "scoped", "description": "d", "system_prompt": "p", "tools": [by_name["search_documents"]]},
        ],
        offered,
    )
    got = {s["name"]: {t.name for t in s["tools"]} for s in specs}
    assert got["general-purpose"] == {"web_search", *READ}
    assert not got["helper"] & (READ | WRITE)
    assert not got["scoped"]


def test_the_description_and_prompt_tell_the_main_agent_and_the_subagent_what_it_can_do():
    spec = next(s for s in LangChainProvider._resolve_subagents(None, _all_tools()) if s["name"] == "general-purpose")
    assert spec["description"] == GENERAL_PURPOSE_DESCRIPTION
    assert "read-only" in spec["description"] and "documents" in spec["description"]
    assert "knowledge" in spec["description"] and "[filename §n]" in spec["description"]
    assert "all tools as the main agent" not in spec["description"]
    assert "[filename §n]" in spec["system_prompt"]
    assert "final message" in spec["system_prompt"]  # the stock text about the final answer stays


# -- real graphs ----------------------------------------------------------------------

ALICE_DOC, ALICE_ATTACH_HERE, ALICE_ATTACH_OTHER, ALICE_DRAFT, BOB_DOC = (uuid.uuid4() for _ in range(5))


def _doc(doc_id, name, **kw):
    return {
        "id": doc_id, "filename": name, "chunks": 1, "chars": 30, "uploaded_at": "2026-12-01T00:00:00",
        "source": "uploaded", "reviewed": None, "kept": None, "collection_id": None, "chat_ids": [],
        "kind": None, "plan_status": None, "bytes": 30, "doc_hash": None, **kw,
    }


class Store:
    """The slice of KGStore the read tools use, per user, with the chat scoping of the real one."""

    def __init__(self):
        self.docs = {
            "alice": [
                _doc(ALICE_DOC, "alice-msa.md"),
                _doc(ALICE_ATTACH_HERE, "here.txt", source="chat_upload", chat_ids=["chat-1"]),
                _doc(ALICE_ATTACH_OTHER, "elsewhere.txt", source="chat_upload", chat_ids=["chat-9"]),
                _doc(ALICE_DRAFT, "draft.md", source="generated", reviewed=False),
            ],
            "bob": [_doc(BOB_DOC, "bob-secrets.md")],
        }
        self.nodes = {
            "bob-node": {"id": uuid.uuid4(), "namespace": "persona", "user_id": "bob", "label": "Bob likes jazz",
                         "summary": "jazz", "node_type": "fact", "provenance": {}},
        }
        self.search_chat_ids: List[Any] = []

    async def list_documents(self, user_id, **kw):
        return list(self.docs.get(user_id, []))

    async def list_collections(self, user_id, **kw):
        return []

    async def get_document(self, user_id, doc_id):
        return next((d for d in self.docs.get(user_id, []) if d["id"] == doc_id), None)

    async def list_doc_chunks(self, user_id, doc_id):
        return [{"chunk_index": 0, "heading": "Intro"}] if await self.get_document(user_id, doc_id) else []

    async def search_doc_chunks(self, user_id, embedding, query, *, chat_id=None, include_generated=False, **kw):
        self.search_chat_ids.append(chat_id)
        out = []
        for d in self.docs.get(user_id, []):
            if d["source"] == "chat_upload" and not (d["kept"] or chat_id in d["chat_ids"]):
                continue
            if d["source"] == "generated" and not include_generated:
                continue
            out.append({
                "summary": f"text of {d['filename']}", "similarity": 0.9, "source": d["source"],
                "attached_here": chat_id in d["chat_ids"], "reviewed": d["reviewed"],
                "provenance": {"filename": d["filename"], "chunk_index": 0},
            })
        return out

    async def get_node(self, node_id):
        return next((n for n in self.nodes.values() if n["id"] == node_id), None)


def call_msg(*calls):
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": i} for n, a, i in calls])


def task(call_id="task-1", brief="read the docs"):
    return call_msg(("task", {"description": brief, "subagent_type": "general-purpose"}, call_id))


async def make_bot(monkeypatch, store, script, user_id="alice", thread_id=None, **kw):
    monkeypatch.setattr("knowledge_graph.recall._default_store", lambda: store)
    monkeypatch.setattr("knowledge_graph.recall._default_embedder", lambda: (lambda q: [0.1]))
    model = new_model(RecordingModel, script=iter(script))
    bot, model, _, _ = await build(
        monkeypatch, model=model, user_id=user_id,
        toolchain=toolchain_with([]), start_kwargs={"thread_id": thread_id} if thread_id else None, **kw,
    )
    return bot, model


def subagent_results(model) -> Dict[str, str]:
    """Tool results the sub-agent saw: the model call that follows its tool calls (the third one)."""
    return {m.tool_call_id: str(m.content) for m in model.calls[2] if isinstance(m, ToolMessage)}


SUB_CALLS = call_msg(
    ("list_documents", {}, "l1"),
    ("search_documents", {"query": "msa", "include_generated": True}, "s1"),
    ("get_document", {"document": "alice-msa.md"}, "g1"),
)


@pytest.mark.asyncio
async def test_the_subagent_reads_the_owners_documents_in_a_real_deep_agent_run(monkeypatch):
    store = Store()
    bot, model = await make_bot(
        monkeypatch, store, [task(), SUB_CALLS, AIMessage(content="see [alice-msa.md §1]"), AIMessage(content="done")]
    )
    assert await bot.send_message("what do my documents say?") == "done"
    got = subagent_results(model)
    listing, hits, outline = got["l1"], got["s1"], got["g1"]
    assert "alice-msa.md" in listing and "here.txt" in listing and "bob-secrets.md" not in listing
    assert "elsewhere.txt" not in listing  # another chat's unkept attachment
    assert "alice-msa.md" in hits and "here.txt" in hits and "elsewhere.txt" not in hits
    assert "bob" not in hits and "text of alice-msa.md" in hits
    assert "[alice-msa.md §1]" in hits or "alice-msa.md §1" in hits  # the citation format is intact
    assert "Document: alice-msa.md" in outline
    # the sub-agent's final message (with its citation) is what the main agent gets back
    main_task_result = next(m for m in model.calls[3] if isinstance(m, ToolMessage))
    assert "[alice-msa.md §1]" in str(main_task_result.content)


@pytest.mark.asyncio
async def test_a_task_thread_sees_what_its_chat_sees(monkeypatch):
    """``<chat>:task:<n>`` (a scheduled run's thread, or any sub-thread) follows its chat for
    attachment visibility in all three document tools."""
    store = Store()
    bot, model = await make_bot(
        monkeypatch, store, [task(), SUB_CALLS, AIMessage(content="ok"), AIMessage(content="done")],
        thread_id="chat-1:task:7",
    )
    await bot.send_message("go")
    got = subagent_results(model)
    assert "here.txt" in got["l1"] and "attached in this chat" in got["l1"]  # status line, not "another chat"
    assert "elsewhere.txt" not in got["l1"] and "elsewhere.txt" not in got["s1"]
    assert "here.txt" in got["s1"]
    assert store.search_chat_ids == ["chat-1"]


@pytest.mark.asyncio
async def test_unreviewed_drafts_only_when_asked_for_exactly_as_for_the_main_agent(monkeypatch):
    store = Store()
    sub = call_msg(("search_documents", {"query": "msa"}, "s1"), ("search_documents", {"query": "msa", "include_generated": True}, "s2"))
    bot, model = await make_bot(monkeypatch, store, [task(), sub, AIMessage(content="ok"), AIMessage(content="done")])
    await bot.send_message("go")
    got = subagent_results(model)
    assert "draft.md" not in got["s1"]
    assert "draft.md" in got["s2"] and "unreviewed" in got["s2"]


@pytest.mark.asyncio
async def test_another_users_data_is_never_reachable(monkeypatch):
    store = Store()
    bob_node = store.nodes["bob-node"]["id"]
    sub = call_msg(
        ("list_documents", {"query": "bob"}, "l1"),
        ("get_document", {"document": "bob-secrets.md"}, "g1"),
        ("get_document", {"document": str(BOB_DOC)}, "g2"),
        ("get_knowledge_node", {"node_id": str(bob_node)}, "k1"),
    )
    bot, model = await make_bot(monkeypatch, store, [task(), sub, AIMessage(content="ok"), AIMessage(content="done")])
    await bot.send_message("go")
    got = subagent_results(model)
    assert "bob-secrets.md" not in got["l1"].replace("'bob'", "") and "No documents match" in got["l1"]
    assert "Document:" not in got["g1"] + got["g2"] and "passages" not in got["g1"] + got["g2"]
    assert "No document of the user's matches" in got["g1"] and "No document of the user's matches" in got["g2"]
    assert "jazz" not in got["k1"] and "not found" in got["k1"]


@pytest.mark.asyncio
async def test_without_a_user_the_tools_return_their_usual_no_user_text(monkeypatch):
    store = Store()
    sub = call_msg(
        ("list_documents", {}, "l1"), ("search_documents", {"query": "msa"}, "s1"), ("get_document", {"document": "x"}, "g1"),
    )
    bot, model = await make_bot(
        monkeypatch, store, [task(), sub, AIMessage(content="ok"), AIMessage(content="done")], user_id="default"
    )
    await bot.send_message("go")
    got = subagent_results(model)
    assert "no user" in got["s1"].lower()
    assert "alice" not in got["l1"] and "alice-msa.md" not in got["l1"] + got["g1"]
    assert store.search_chat_ids == []  # nothing was searched


@pytest.mark.asyncio
async def test_search_knowledge_runs_for_the_owner(monkeypatch):
    seen = []

    async def fake_search(query, top_k=5, recent=False, *, user_id=None, **kw):
        seen.append(user_id)
        return f"memory for {user_id}"

    monkeypatch.setattr("knowledge_graph.recall.search_memory", fake_search)
    sub = call_msg(("search_knowledge", {"query": "jazz"}, "k1"))
    bot, model = await make_bot(monkeypatch, Store(), [task(), sub, AIMessage(content="ok"), AIMessage(content="done")])
    await bot.send_message("go")
    assert seen == ["alice"] and subagent_results(model)["k1"] == "memory for alice"


class BriefModel(BaseChatModel):
    """Decides by the first human message: ``go-<user>`` spawns two ``task`` calls (A and B);
    a sub-agent (briefs ``A``/``B``) calls one read tool after a pause so runs interleave."""

    seen: List[tuple] = Field(default_factory=list)
    spawn: bool = True

    @property
    def _llm_type(self) -> str:
        return "brief-model"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise NotImplementedError

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        await asyncio.sleep(0.02)
        brief = next(m.content for m in messages if isinstance(m, HumanMessage))
        results = [m for m in messages if isinstance(m, ToolMessage)]
        if str(brief).startswith("go"):
            if results:
                msg = AIMessage(content="all done")
            else:
                msg = AIMessage(content="", tool_calls=[
                    {"name": "task", "args": {"description": d, "subagent_type": "general-purpose"}, "id": f"task_{d}"}
                    for d in ("A", "B")
                ])
        elif results:
            self.seen.append((brief, str(results[-1].content)))
            msg = AIMessage(content="report")
        else:
            name = "list_documents" if brief == "A" else "search_documents"
            args = {} if brief == "A" else {"query": "msa"}
            msg = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c_{brief}"}])
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.mark.asyncio
async def test_concurrent_subagents_and_concurrent_chats_never_mix_users(monkeypatch):
    store = Store()
    monkeypatch.setattr("knowledge_graph.recall._default_store", lambda: store)
    monkeypatch.setattr("knowledge_graph.recall._default_embedder", lambda: (lambda q: [0.1]))
    models, bots = {}, {}
    for user in ("alice", "bob"):
        models[user] = BriefModel(profile={"max_input_tokens": 100_000})
        bots[user], _, _, _ = await build(
            monkeypatch, model=models[user], user_id=user, toolchain=toolchain_with([]),
        )
    replies = await asyncio.gather(*(bots[u].send_message(f"go-{u}") for u in ("alice", "bob")))
    assert replies == ["all done", "all done"]
    for user, other in (("alice", "bob"), ("bob", "alice")):
        seen = dict(models[user].seen)
        assert set(seen) == {"A", "B"}  # both sub-agents of the chat ran (in parallel)
        for text in seen.values():
            assert f"{user}-msa.md" in text or "bob-secrets.md" in text or user == "alice"
            assert f"{other}-" not in text
    assert "bob-secrets.md" in dict(models["bob"].seen)["A"]
    assert "bob-secrets.md" in dict(models["bob"].seen)["B"]
    assert "alice-msa.md" in dict(models["alice"].seen)["A"]
    assert "alice-msa.md" in dict(models["alice"].seen)["B"]


@pytest.mark.asyncio
async def test_sub_agent_reads_taint_the_parent_chat_through_the_task_call(monkeypatch):
    """The checkpoint of the chat holds only the main agent's messages: the sub-agent's reads
    are not in it, but the ``task`` call is, and ``task`` is not a local (conversation-safe)
    tool. So the turn is not local, the chat is not clean (no self-model change, no conversation
    note from it) and the grounding record says so, exactly as if the main agent had searched
    the web."""
    from knowledge_graph.compiler import CONVERSATION_SAFE_TOOLS, _messages_all_local
    from sparky import grounding

    store = Store()
    bot, model = await make_bot(
        monkeypatch, store, [task(), SUB_CALLS, AIMessage(content="see [alice-msa.md §1]"), AIMessage(content="done")]
    )
    await bot.send_message("go")
    messages = await bot.provider.get_thread_messages("chat-1")
    names = [c["name"] for m in messages for c in (getattr(m, "tool_calls", None) or [])]
    assert names == ["task"]  # nothing the sub-agent did is attributed to another thread
    assert "task" not in CONVERSATION_SAFE_TOOLS
    assert not _messages_all_local(messages)
    assert not grounding.turn_is_local(messages)
    record = grounding.build_record(
        final_text="done", turn_messages=messages, user_text="go", earlier=[], prompt_text="",
    )
    assert record["local_turn"] is False and record["tool_calls"] == 1
