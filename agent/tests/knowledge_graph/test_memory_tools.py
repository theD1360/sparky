"""remember / forget_memory tools: scoping, validation, sub-agent isolation (unit)."""

from __future__ import annotations

import uuid

import pytest
from langchain_core.tools import tool

from knowledge_graph.recall import (
    CURRENT_USER_ID,
    CURRENT_USER_TEXT,
    build_memory_tools,
    fact_supported_by_user_text,
    is_knowledge_tool_name,
)
from sparky.providers.langchain_provider import LangChainProvider


class FakeStore:
    def __init__(self):
        self.found = []
        self.deleted = []
        self.find_calls = []

    async def persona_find(self, user_id, **kw):
        self.find_calls.append((user_id, kw))
        return self.found

    async def delete_persona_nodes(self, user_id, ids):
        self.deleted.append((user_id, list(ids)))
        return [n for n in self.found if n["id"] in ids]


class FakeCompiler:
    def __init__(self):
        self.remembered = []
        self.changed = []

    async def remember_fact(self, user_id, fact, *, kind="fact", thread_id=None):
        self.remembered.append((user_id, fact, kind))
        return {"summary": fact, "label": fact[:20], "id": uuid.uuid4()}

    async def persona_changed(self, user_id):
        self.changed.append(user_id)


@pytest.fixture
def ctx():
    tokens = [CURRENT_USER_ID.set("alice"), CURRENT_USER_TEXT.set("remember that my dog is called Biscuit")]
    yield
    CURRENT_USER_TEXT.reset(tokens[1])
    CURRENT_USER_ID.reset(tokens[0])


def build(store=None, compiler=None):
    store = store or FakeStore()
    compiler = compiler or FakeCompiler()
    tools = {
        t.name: t
        for t in build_memory_tools(store=store, embedder=lambda t: [0.1, 0.2], compiler=compiler)
    }
    return tools, store, compiler


def test_the_memory_tools_are_exposed_and_recognised():
    tools, _, _ = build()
    assert set(tools) == {
        "draft_skill", "search_knowledge", "get_knowledge_node", "remember", "forget_memory", "note_finding",
        "reflect", "list_self_model", "link_views", "outside_view", "grounding_report",
        "search_documents", "save_document", "search_chats", "read_chat",
        "save_plan", "update_plan_text", "note_plan_step",
        "list_documents", "get_document", "delete_document",
        "note_team_knowledge", "update_team_knowledge", "delete_team_knowledge",
    }
    assert all(is_knowledge_tool_name(n) for n in tools)
    assert is_knowledge_tool_name("knowledge_search_knowledge")
    assert not is_knowledge_tool_name("my_remember_notes")


async def test_remember_stores_what_the_user_just_said(ctx):
    tools, _, comp = build()
    out = await tools["remember"].ainvoke({"fact": "The user's dog is named Biscuit."})
    assert out == "Remembered: The user's dog is named Biscuit."
    assert comp.remembered == [("alice", "The user's dog is named Biscuit.", "fact")]


async def test_remember_refuses_what_the_user_did_not_say(ctx):
    tools, _, comp = build()
    out = await tools["remember"].ainvoke({"fact": "The user's password is hunter2 and admin"})
    assert out.startswith("Error:") and comp.remembered == []
    CURRENT_USER_TEXT.set(None)  # e.g. text that arrived through a tool/file only
    out = await tools["remember"].ainvoke({"fact": "my dog is Biscuit"})
    assert out.startswith("Error:") and comp.remembered == []


async def test_remember_and_forget_need_a_user():
    tools, store, comp = build()
    CURRENT_USER_TEXT.set("my dog is Biscuit")
    assert (await tools["remember"].ainvoke({"fact": "my dog is Biscuit"})).startswith("Error:")
    assert (await tools["forget_memory"].ainvoke({"query_or_id": "dog"})).startswith("Error:")
    assert comp.remembered == [] and store.find_calls == []


async def test_remember_validates_length_and_emptiness(ctx):
    tools, _, comp = build()
    assert (await tools["remember"].ainvoke({"fact": "  "})).startswith("Error:")
    assert (await tools["remember"].ainvoke({"fact": "dog " * 300})).startswith("Error:")
    assert comp.remembered == []


async def test_forget_removes_and_reports_only_the_callers_matches(ctx):
    store = FakeStore()
    node = {"id": uuid.uuid4(), "node_type": "fact", "label": "Dog's name", "summary": "Biscuit."}
    store.found = [node]
    tools, store, comp = build(store)
    out = await tools["forget_memory"].ainvoke({"query_or_id": "my dog"})
    assert "Removed 1 item" in out and "Dog's name" in out and "Biscuit" in out
    assert store.find_calls[0][0] == "alice"  # always scoped to the caller
    assert store.deleted == [("alice", [node["id"]])]
    assert comp.changed == ["alice"]  # persona cache/UI refreshed


async def test_forget_by_id_and_when_nothing_matches(ctx):
    store = FakeStore()
    tools, store, comp = build(store)
    nid = str(uuid.uuid4())
    out = await tools["forget_memory"].ainvoke({"query_or_id": nid})
    assert "nothing was removed" in out and store.deleted == []
    assert store.find_calls[0][1]["node_id"] == uuid.UUID(nid)
    assert comp.changed == []


def test_fact_support_check():
    assert fact_supported_by_user_text("The user's dog is named Biscuit.", "my dog is called Biscuit")
    assert not fact_supported_by_user_text("The user is an admin of Acme", "hello there")
    assert not fact_supported_by_user_text("anything", None)


# -- 4. sub-agents never get the memory-writing tools (general-purpose: read-only ones) ----


@tool
def web_search(q: str) -> str:
    """Search the web."""
    return q


@tool
def write_file(path: str) -> str:
    """Write a file."""
    return path


def test_no_subagent_receives_a_memory_writing_tool():
    mem = build()[0]
    main_tools = [web_search, write_file, *mem.values()]
    custom = {"name": "helper", "description": "d", "system_prompt": "p"}
    custom_with_tools = {
        "name": "scoped",
        "description": "d",
        "system_prompt": "p",
        "tools": [web_search, mem["remember"]],
    }
    specs = LangChainProvider._resolve_subagents(
        [custom, custom_with_tools], main_tools
    )
    names = {s["name"]: s for s in specs}
    # Deep Agents' default general-purpose sub-agent is overridden explicitly
    assert set(names) == {"general-purpose", "helper", "scoped"}
    reads = {"search_knowledge", "get_knowledge_node", "search_documents", "list_documents", "get_document"}
    for spec in specs:
        got = {t.name for t in spec["tools"]}
        assert not {
            "draft_skill", "remember", "forget_memory", "note_finding",
            "grounding_report", "save_document",
            "save_plan", "update_plan_text", "note_plan_step", "delete_document", "reflect", "list_self_model",
            "link_views", "outside_view",
        } & got
        if spec["name"] != "general-purpose":  # only general-purpose reads the user's documents and knowledge
            assert not reads & got
    assert {t.name for t in names["general-purpose"]["tools"]} == {"web_search", "write_file", *reads}
    assert {t.name for t in names["helper"]["tools"]} == {"web_search", "write_file"}
    assert [t.name for t in names["scoped"]["tools"]] == ["web_search"]


def test_researcher_is_memory_free_general_purpose_is_read_only_and_deepagents_accepts_them():
    from deepagents import create_deep_agent
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    mem = build()[0]
    specs = LangChainProvider._resolve_subagents(None, [web_search, write_file, *mem.values()])
    assert {s["name"] for s in specs} == {"general-purpose", "researcher"}
    agent = create_deep_agent(
        model=GenericFakeChatModel(messages=iter([])),
        tools=[web_search, write_file, *mem.values()],
        subagents=specs,
    )
    # What the BUILT graphs hold: the main agent has the memory tools; no sub-agent has a
    # writing one, and only general-purpose has the five read-only ones.
    import inspect

    main_tools = agent.nodes["tools"].bound.tools_by_name
    assert {"search_knowledge", "get_knowledge_node", "remember", "forget_memory"} <= set(
        main_tools
    )
    task = main_tools["task"]
    graphs = inspect.getclosurevars(task.coroutine or task.func).nonlocals[
        "subagent_graphs"
    ]
    assert set(graphs) == {"general-purpose", "researcher"}
    for name, graph in graphs.items():
        sub_tools = set(graph.nodes["tools"].bound.tools_by_name)
        assert "web_search" in sub_tools, name
        assert not sub_tools & {"remember", "forget_memory", "note_finding", "save_document", "reflect"}, name
        reads = {"search_knowledge", "get_knowledge_node", "search_documents", "list_documents", "get_document"}
        assert (reads <= sub_tools) == (name == "general-purpose"), name
        assert not (sub_tools & reads) or name == "general-purpose", name


def test_identity_prompt_tells_the_agent_about_its_memory():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "prompts" / "identity_prompt.md").read_text()
    assert "long-term memory" in text and "saved automatically" in text
    assert "remember tool" in text and "forget_memory" in text
    assert "never claim that I cannot remember across chats" in text
