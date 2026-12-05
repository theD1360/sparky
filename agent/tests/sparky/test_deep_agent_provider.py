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
def read_file(path: str) -> str:
    """Sparky tool that clashes with the Deep Agents built-in."""
    return f"sparky:{path}"


@tool
def list_directory(path: str) -> str:
    """List a workspace directory."""
    return f"listing:{path}"


@tool
def execute(code: str) -> str:
    """Sparky tool whose name Deep Agents reserves for its sandbox shell."""
    return f"ran:{code}"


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
async def test_clashing_sparky_tool_is_dropped_for_builtin():
    calls: List[tuple] = []

    async def execute_tool(name: str, args: dict) -> ToolResult:
        calls.append((name, args))
        return ToolResult(status="success", result="listing")

    provider = _provider()
    agent, safe_to_original = _init(
        provider,
        [_call("list_directory", {"path": "."}), AIMessage(content="done")],
        langchain_tools=[read_file, list_directory, execute],
        execute_tool_callback=execute_tool,
    )
    response = await provider.send_message("list it", thread_id="t")

    assert agent is provider.agent
    # Sparky's read_file and execute are gone; only non-clashing tools remain.
    assert safe_to_original == {
        "list_directory": "list_directory",
        # In-process long-term memory tools are always added with Postgres.
        "search_knowledge": "search_knowledge",
        "get_knowledge_node": "get_knowledge_node",
        "remember": "remember",
        "forget_memory": "forget_memory",
    }
    bound = _ScriptedModel.bound_tool_names
    assert len(bound) == len(set(bound))
    assert {"read_file", "task", "list_directory"} <= set(bound)
    assert calls == [("list_directory", {"path": "."})]
    assert response.content == "done"


@pytest.mark.asyncio
async def test_builtin_read_file_handles_the_call():
    provider = _provider()
    _init(
        provider,
        [_call("read_file", {"file_path": "/missing.txt"}), AIMessage(content="ok")],
        langchain_tools=[read_file, list_directory],
    )
    result = await provider.agent.ainvoke(
        {"messages": [("user", "go")]},
        config={"configurable": {"thread_id": "t"}},
    )

    tool_messages = [m for m in result["messages"] if type(m).__name__ == "ToolMessage"]
    assert len(tool_messages) == 1
    # Answered by the Deep Agents file system, not sparky's tool.
    assert "sparky:" not in str(tool_messages[0].content)
