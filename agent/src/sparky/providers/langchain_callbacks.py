"""LangChain callback handlers for event dispatching."""

import logging
from typing import Any, Dict, Iterable, List, Optional

from events import BotEvents
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult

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
        self._builtin_runs: Dict[Any, str] = {}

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
                    await self.events.async_dispatch(BotEvents.THOUGHT, text.strip())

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
            self._builtin_runs[kwargs.get("run_id")] = tool_name
            await self.events.async_dispatch(BotEvents.TOOL_USE, tool_name, tool_args)

    async def _finish_builtin(self, run_id: Any, output: Any, status: str) -> None:
        tool_name = self._builtin_runs.pop(run_id, None)
        if tool_name is None:
            return
        content = getattr(output, "content", output)
        text = content if isinstance(content, str) else str(content)
        if len(text) > MAX_BUILTIN_RESULT_CHARS:
            text = text[:MAX_BUILTIN_RESULT_CHARS] + "\n...[truncated]"
        await self.events.async_dispatch(BotEvents.TOOL_RESULT, tool_name, text, status)

    async def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        """Called when a tool finishes (built-in tools only; see on_tool_start)."""
        await self._finish_builtin(kwargs.get("run_id"), output, "success")

    async def on_tool_error(self, error: BaseException, **kwargs: Any) -> None:
        """Called when a tool errors (built-in tools only; see on_tool_start)."""
        await self._finish_builtin(kwargs.get("run_id"), str(error), "error")
