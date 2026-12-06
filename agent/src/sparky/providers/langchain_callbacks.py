"""LangChain callback handlers for event dispatching."""

import logging
from typing import Any, Dict, Iterable, List, Optional

from events import BotEvents
from ..call_context import CallIdentity, identity_from_metadata
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult
from langgraph.types import Command

logger = logging.getLogger(__name__)

# Built-in tool output sent to the UI / stored in the history (the model still
# receives the full output).
MAX_BUILTIN_RESULT_CHARS = 20_000


def _normalize_llm_content(content: Any) -> str:
    """Flatten structured LLM content into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") or part.get("thinking")
                if text:
                    parts.append(str(text))
            else:
                text = getattr(part, "text", None)
                if text:
                    parts.append(str(text))
        return "\n".join(p for p in parts if p).strip()
    return str(content)


def _tool_output_text(output: Any) -> str:
    """The text a tool result carries, as the model sees it.

    A tool that returns a langgraph ``Command`` (``task``, ``write_todos``) puts
    its result in ``update["messages"]``: the last ToolMessage is the text, not
    the ``Command`` repr.
    """
    update = getattr(output, "update", None) if isinstance(output, Command) else None
    if isinstance(update, dict) and update.get("messages"):
        output = update["messages"][-1]
    content = getattr(output, "content", output)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _normalize_llm_content(content)
    return str(content)


class LangChainEventCallbackHandler(AsyncCallbackHandler):
    """Callback handler that dispatches events for tool calls and thoughts."""

    def __init__(
        self,
        events: Any,
        executed_tool_calls: List[Dict[str, Any]],
        wrapped_tool_names: Optional[Iterable[str]] = None,
    ):
        """Initialize the callback handler.

        Args:
            events: Events system for dispatching events
            executed_tool_calls: List to append executed tool calls to
            wrapped_tool_names: Names of the tools that report their own TOOL_USE /
                TOOL_RESULT events through ``AgentOrchestrator.execute_tool_call``.
                Every other tool (the Deep Agents built-ins: file tools,
                ``execute``, ``task``) is reported from here instead.
        """
        super().__init__()
        self.events = events
        self.executed_tool_calls = executed_tool_calls
        self._wrapped_tool_names = frozenset(wrapped_tool_names or ())
        self._builtin_runs: Dict[Any, tuple] = {}
        # Identity (parent task call, agent name) of each running model call.
        self._llm_identities: Dict[Any, CallIdentity] = {}

    async def on_chat_model_start(
        self,
        serialized: Dict[str, Any],
        messages: List[List[Any]],
        *,
        run_id: Any = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Remember which sub-agent a model call belongs to (the prompt is ignored)."""
        self._llm_identities[run_id] = identity_from_metadata(metadata)

    def reset(self) -> None:
        """Forget every run still tracked (the turn ended, possibly cancelled)."""
        self._builtin_runs.clear()
        self._llm_identities.clear()

    async def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self._llm_identities.pop(kwargs.get("run_id"), None)

    async def on_llm_start(
        self, serialized: Dict[str, Any], prompts: List[str], **kwargs: Any
    ) -> None:
        """Called when the LLM starts running."""
        # Do not treat prompts as thoughts — they include the full chat transcript
        # (e.g. "Human: ...") and were being saved as thought bubbles.
        return

    async def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        """Called when a new token is generated."""
        # Could dispatch streaming events here if needed
        pass

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        """Called when the LLM finishes running."""
        identity = self._llm_identities.pop(kwargs.get("run_id"), None)
        extra = identity.event_kwargs(with_call_id=False) if identity else {}
        # Only emit thoughts when the model produced reasoning ahead of tool calls.
        if not response.generations:
            return
        for gen_list in response.generations:
            for gen in gen_list:
                message = getattr(gen, "message", None)
                if message is None:
                    continue
                tool_calls = getattr(message, "tool_calls", None)
                if not tool_calls:
                    continue
                content = getattr(message, "content", None)
                text = _normalize_llm_content(content)
                if text and text.strip():
                    await self.events.async_dispatch(
                        BotEvents.THOUGHT, text.strip(), **extra
                    )

    async def on_tool_start(
        self, serialized: Dict[str, Any], input_str: str, **kwargs: Any
    ) -> None:
        """Called when a tool starts running.

        Wrapped (MCP / in-process) tools emit their UI/persistence events from
        AgentOrchestrator.execute_tool_call, so for them this only tracks
        executed_tool_calls. Built-in tools are reported here.
        """
        tool_name = serialized.get("name", "") or kwargs.get("name", "")
        inputs = kwargs.get("inputs")
        if isinstance(inputs, dict):
            tool_args = inputs
        elif isinstance(input_str, dict):
            tool_args = input_str
        else:
            try:
                import json

                tool_args = json.loads(input_str) if input_str else {}
            except (json.JSONDecodeError, TypeError):
                tool_args = {"input": input_str} if input_str else {}

        self.executed_tool_calls.append({"name": tool_name, "arguments": tool_args})

        if tool_name and tool_name not in self._wrapped_tool_names:
            run_id = kwargs.get("run_id")
            # No tool_call_id: no call_id either (the UI then pairs by tool name);
            # run_id stays the internal key only.
            identity = identity_from_metadata(
                kwargs.get("metadata"), kwargs.get("tool_call_id")
            )
            self._builtin_runs[run_id] = (tool_name, identity)
            await self.events.async_dispatch(
                BotEvents.TOOL_USE, tool_name, tool_args, **identity.event_kwargs()
            )

    async def _finish_builtin(self, run_id: Any, output: Any, status: str) -> None:
        entry = self._builtin_runs.pop(run_id, None)
        if entry is None:
            return
        tool_name, identity = entry
        text = _tool_output_text(output)
        if len(text) > MAX_BUILTIN_RESULT_CHARS:
            text = text[:MAX_BUILTIN_RESULT_CHARS] + "\n...[truncated]"
        await self.events.async_dispatch(
            BotEvents.TOOL_RESULT, tool_name, text, status, **identity.event_kwargs()
        )

    async def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        """Called when a tool finishes (built-in tools only; see on_tool_start)."""
        await self._finish_builtin(kwargs.get("run_id"), output, "success")

    async def on_tool_error(self, error: BaseException, **kwargs: Any) -> None:
        """Called when a tool errors (built-in tools only; see on_tool_start)."""
        await self._finish_builtin(kwargs.get("run_id"), str(error), "error")
