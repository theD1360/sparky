"""LangChainProvider builds a Deep Agent and defers to its built-in tools."""

from __future__ import annotations

from typing import Any, List
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from sparky.providers import LangChainProvider, ProviderConfig
from sparky.tool_registry import ToolResult


class _ScriptedModel(GenericFakeChatModel):
    """Fake chat model that records the tool names it was bound with."""

    bound_tool_names: List[str] = []

    def bind_tools(self, tools: Any, **kwargs: Any):
        type(self).bound_tool_names = [
            getattr(t, "name", None) or t.get("name") for t in tools
        ]
        return self


@tool
def list_directory(path: str) -> str:
    """List a workspace directory."""
    return f"listing:{path}"


@tool
def fetch(url: str) -> str:
    """Fetch a page (web tool the researcher gets)."""
    return f"page:{url}"


def _call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "c1"}])


def _init(provider: LangChainProvider, messages: List[AIMessage], **kwargs: Any):
    kwargs.setdefault("checkpointer", InMemorySaver())
    with patch(
        "sparky.providers.langchain_provider.create_chat_model",
        return_value=_ScriptedModel(messages=iter(messages)),
    ):
        return provider.initialize_model(**kwargs)


def _provider() -> LangChainProvider:
    return LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))


@pytest.mark.asyncio
async def test_sparky_tools_run_next_to_the_builtins():
    calls: List[tuple] = []

    async def execute_tool(name: str, args: dict) -> ToolResult:
        calls.append((name, args))
        return ToolResult(status="success", result="listing")

    provider = _provider()
    agent, safe_to_original = _init(
        provider,
        [_call("list_directory", {"path": "."}), AIMessage(content="done")],
        langchain_tools=[list_directory],
        execute_tool_callback=execute_tool,
    )
    response = await provider.send_message("list it", thread_id="t")

    assert agent is provider.agent
    assert safe_to_original == {
        "list_directory": "list_directory",
        # In-process long-term memory tools are always added with Postgres.
        "draft_skill": "draft_skill",
        "search_knowledge": "search_knowledge",
        "get_knowledge_node": "get_knowledge_node",
        "remember": "remember",
        "forget_memory": "forget_memory",
        "note_finding": "note_finding",
        "reflect": "reflect",
        "list_self_model": "list_self_model",
        "link_views": "link_views",
        "outside_view": "outside_view",
        "grounding_report": "grounding_report",
        "search_documents": "search_documents",
        "save_document": "save_document",
        "save_plan": "save_plan",
        "update_plan_text": "update_plan_text",
        "note_plan_step": "note_plan_step",
        "list_documents": "list_documents",
        "get_document": "get_document",
        "delete_document": "delete_document",
        "note_team_knowledge": "note_team_knowledge",
        "update_team_knowledge": "update_team_knowledge",
        "delete_team_knowledge": "delete_team_knowledge",
    }
    bound = _ScriptedModel.bound_tool_names
    assert len(bound) == len(set(bound))
    assert {"read_file", "task", "list_directory"} <= set(bound)
    assert calls == [("list_directory", {"path": "."})]
    assert response.content == "done"


@pytest.mark.asyncio
async def test_builtin_read_file_reads_the_real_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "shell")
    (tmp_path / "README.md").write_text("hello from disk\n")
    provider = _provider()
    _init(
        provider,
        [_call("read_file", {"file_path": "/README.md"}), AIMessage(content="ok")],
        langchain_tools=[list_directory],
    )
    result = await provider.agent.ainvoke(
        {"messages": [("user", "go")]},
        config={"configurable": {"thread_id": "t"}},
    )

    tool_messages = [m for m in result["messages"] if type(m).__name__ == "ToolMessage"]
    assert len(tool_messages) == 1
    assert "hello from disk" in str(tool_messages[0].content)
    assert "execute" in _ScriptedModel.bound_tool_names


@pytest.mark.asyncio
async def test_state_backend_keeps_files_virtual(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "state")
    (tmp_path / "README.md").write_text("real file\n")
    provider = _provider()
    _init(
        provider,
        [_call("read_file", {"file_path": "/README.md"}), AIMessage(content="ok")],
        langchain_tools=[list_directory],
    )
    result = await provider.agent.ainvoke(
        {"messages": [("user", "go")]},
        config={"configurable": {"thread_id": "t"}},
    )
    tool_messages = [m for m in result["messages"] if type(m).__name__ == "ToolMessage"]
    assert "real file" not in str(tool_messages[0].content)
    assert "execute" not in _ScriptedModel.bound_tool_names


@pytest.mark.asyncio
async def test_filesystem_backend_has_no_execute(tmp_path, monkeypatch):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "filesystem")
    provider = _provider()
    _init(provider, [AIMessage(content="ok")], langchain_tools=[list_directory])
    await provider.send_message("hi", thread_id="t")
    assert "write_file" in _ScriptedModel.bound_tool_names
    assert "execute" not in _ScriptedModel.bound_tool_names


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["shell", "filesystem"])
async def test_permissions_deny_writes_to_secrets_and_allow_source(
    tmp_path, monkeypatch, mode
):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", mode)
    (tmp_path / "src").mkdir()
    provider = _provider()
    _init(
        provider,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"file_path": "/.env", "content": "X=1"},
                        "id": "a",
                    },
                    {
                        "name": "write_file",
                        "args": {"file_path": "/src/ok.py", "content": "x = 1\n"},
                        "id": "b",
                    },
                ],
            ),
            AIMessage(content="done"),
        ],
        langchain_tools=[list_directory],
    )
    await provider.agent.ainvoke(
        {"messages": [("user", "go")]},
        config={"configurable": {"thread_id": "t"}},
    )
    assert not (tmp_path / ".env").exists()
    assert (tmp_path / "src" / "ok.py").read_text() == "x = 1\n"


@pytest.mark.asyncio
async def test_tool_call_limit_ends_the_run_with_a_message(monkeypatch, tmp_path):
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_MAX_TOOL_CALLS", "1")
    provider = _provider()
    _init(
        provider,
        [
            _call("list_directory", {"path": "a"}),
            _call("list_directory", {"path": "b"}),
            AIMessage(content="never reached"),
        ],
        langchain_tools=[list_directory],
    )
    result = await provider.agent.ainvoke(
        {"messages": [("user", "go")]},
        config={"configurable": {"thread_id": "t"}},
    )
    final = result["messages"][-1]
    assert type(final).__name__ == "AIMessage"
    assert "limit" in str(final.content).lower()


def test_researcher_gets_web_tools_only_and_no_execute_or_write(monkeypatch, tmp_path):
    from sparky.providers.langchain_provider import LangChainProvider

    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    specs = LangChainProvider._resolve_subagents(None, [list_directory, fetch])
    researcher = next(sp for sp in specs if sp["name"] == "researcher")
    assert [t.name for t in researcher["tools"]] == ["fetch"]
    fs = [m for m in researcher["middleware"] if type(m).__name__ == "FilesystemMiddleware"]
    assert len(fs) == 1
    assert [t.name for t in fs[0].tools] == ["read_file"]


@pytest.mark.asyncio
async def test_builtin_tool_calls_are_reported_but_wrapped_ones_are_not_twice(
    tmp_path, monkeypatch
):
    """Built-ins (read_file, execute, ...) emit TOOL_USE/TOOL_RESULT from the
    callback handler; wrapped tools leave that to the orchestrator."""
    from events import BotEvents
    from utils.events import Events

    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    (tmp_path / "a.txt").write_text("hi\n")
    seen: List[tuple] = []
    events = Events()

    async def on_use(name, args, **ids):
        seen.append(("use", name))

    async def on_result(name, text, status, **ids):
        seen.append(("result", name, status))

    events.subscribe(BotEvents.TOOL_USE, on_use)
    events.subscribe(BotEvents.TOOL_RESULT, on_result)

    async def execute_tool(name: str, args: dict) -> ToolResult:
        return ToolResult(status="success", result="listing")

    provider = _provider()
    _init(
        provider,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "read_file", "args": {"file_path": "/a.txt"}, "id": "1"},
                    {"name": "list_directory", "args": {"path": "."}, "id": "2"},
                ],
            ),
            AIMessage(content="done"),
        ],
        langchain_tools=[list_directory],
        execute_tool_callback=execute_tool,
    )
    await provider.send_message(
        "go", thread_id="t", events=events, executed_tool_calls=[]
    )
    assert ("use", "read_file") in seen
    assert ("result", "read_file", "success") in seen
    # the wrapped tool is not reported by the callback handler (the orchestrator does)
    assert not [e for e in seen if e[1] == "list_directory"]


@pytest.mark.asyncio
async def test_unattended_config_with_filesystem_mode_overrides_a_shell_env(tmp_path, monkeypatch):
    """What the model is offered (not the config value) has no ``execute``: the unattended
    scheduled-run provider is built with backend_mode='filesystem' even where the process
    default is the shell backend."""
    monkeypatch.setenv("SPARKY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("SPARKY_AGENT_BACKEND", "shell")
    provider = LangChainProvider(
        ProviderConfig(
            model_name="gemini-test", api_key="k", backend_mode="filesystem", unattended=True
        )
    )
    _init(provider, [AIMessage(content="ok")], langchain_tools=[list_directory])
    await provider.send_message("hi", thread_id="t")
    assert "execute" not in _ScriptedModel.bound_tool_names
    assert "read_file" in _ScriptedModel.bound_tool_names

    shell = LangChainProvider(ProviderConfig(model_name="gemini-test", api_key="k"))
    _init(shell, [AIMessage(content="ok")], langchain_tools=[list_directory])
    await shell.send_message("hi", thread_id="t")
    assert "execute" in _ScriptedModel.bound_tool_names  # control: the default does offer it
