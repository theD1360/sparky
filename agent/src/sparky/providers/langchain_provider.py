"""Provider-agnostic LLM provider built on LangChain chat models and Deep Agents."""

import asyncio
import base64
import datetime
import json
import logging
import os
import traceback
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from events import BotEvents

from deepagents import create_deep_agent

try:
    from langchain.agents.middleware import ToolRetryMiddleware
    from langchain.agents.middleware.summarization import SummarizationMiddleware
except ImportError:
    try:
        from langchain.agents.middleware import SummarizationMiddleware, ToolRetryMiddleware
    except ImportError:
        SummarizationMiddleware = None
        ToolRetryMiddleware = None

try:
    from langchain_classic.memory import ConversationBufferMemory
except ImportError:
    from langchain.memory import ConversationBufferMemory
from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.tools import BaseTool

from .base import LLMProvider, ProviderConfig
from .langchain_callbacks import LangChainEventCallbackHandler
from .middleware_tool_wrapper import MiddlewareToolWrapper
from ..chat_models import (
    GOOGLE_PROVIDER,
    PROVIDER_API_KEY_ENV,
    create_chat_model,
    model_provider,
    split_model_name,
)
from ..gemini_schema import (
    gemini_automatic_function_calling_kwarg,
    tools_with_gemini_safe_arg_schemas,
)

logger = logging.getLogger(__name__)

# Tool names Deep Agents owns (file system, shell and sub-agents). A sparky tool
# with one of these names is dropped so the built-in is used as-is. `execute` is
# only offered by Deep Agents when its backend is a sandbox; on the default
# backend it hides any tool with that name, so a sparky `execute` can't be kept.
DEEP_AGENT_BUILTIN_TOOL_NAMES = frozenset(
    {
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "execute",
        "task",
    }
)

# Used when neither config, env nor the model profile gives a context window.
DEFAULT_CONTEXT_WINDOW = 128_000

# Gemini fallback for when no model profile is available (model not initialized
# yet, or a model LangChain has no profile for). Matched by substring, in order.
GEMINI_CONTEXT_WINDOWS = {
    "gemini-1.5-pro": 2_097_152,
    "gemini-pro-vision": 16_384,
    "gemini-pro": 32_768,
}
GEMINI_DEFAULT_CONTEXT_WINDOW = 1_048_576


class LangChainProvider(LLMProvider):
    """LLM provider for any LangChain chat model.

    ``config.model_name`` is ``provider:model`` (see ``sparky.chat_models``), e.g.
    ``google_genai:gemini-2.5-flash`` or ``openai:<model>`` for an
    OpenAI-compatible gateway such as OmniRoute.
    """

    def __init__(self, config: ProviderConfig):
        """Initialize the provider.

        Args:
            config: Provider configuration with model_name and api_key
        """
        super().__init__(config)
        self._safe_to_original: Dict[str, str] = {}
        self._original_tools: Dict[str, BaseTool] = {}
        self.agent: Optional[Any] = None  # Deep agent created with create_deep_agent
        self._event_handler: Optional[Any] = None
        self._summary_token_threshold: Optional[float] = (
            None  # Will be set from orchestrator
        )

    @property
    def provider_name(self) -> Optional[str]:
        """LangChain provider the configured model resolves to (None = inferred)."""
        return model_provider(self.config.model_name)

    def configure(self) -> None:
        """Resolve the API key for the configured model's provider.

        Fails early for the hosted providers sparky knows the key variable of;
        other providers are left to validate their own credentials.
        """
        load_dotenv()
        provider = self.provider_name
        env_var = PROVIDER_API_KEY_ENV.get(provider or "")
        if self.config.api_key or env_var is None:
            return
        api_key = os.getenv(env_var)
        if not api_key:
            raise ValueError(
                f"API key for provider '{provider}' not found. Set the {env_var} "
                "environment variable or pass it in the ProviderConfig."
            )
        self.config.api_key = api_key

    def _provider_model_kwargs(self) -> Dict[str, Any]:
        """Extra model kwargs that only apply to the resolved provider."""
        if self.provider_name != GOOGLE_PROVIDER:
            return {}
        disable_afc = os.getenv("SPARKY_GEMINI_DISABLE_AFC", "false").lower() in (
            "1",
            "true",
            "yes",
        )
        try:
            max_afc_calls = int(os.getenv("SPARKY_GEMINI_AFC_MAX_REMOTE_CALLS", "10"))
        except ValueError:
            max_afc_calls = 10
        afc_kwarg = gemini_automatic_function_calling_kwarg(
            disable_afc=disable_afc,
            max_remote_calls=max_afc_calls,
        )
        if afc_kwarg is None:
            return {}
        return {"automatic_function_calling": afc_kwarg}

    def _create_llm(self, model_name: str, **kwargs: Any) -> Any:
        """Create a chat model that always knows its context window.

        Middleware that works in fractions of the context (summarization) needs
        ``profile["max_input_tokens"]``. Models LangChain has no profile for,
        such as gateway aliases like ``openai:auto``, get one from
        ``get_model_context_window()``.
        """
        llm = create_chat_model(model_name, api_key=self.config.api_key, **kwargs)
        profile = getattr(llm, "profile", None) or {}
        if profile.get("max_input_tokens"):
            return llm
        return create_chat_model(
            model_name,
            api_key=self.config.api_key,
            profile={**profile, "max_input_tokens": self.get_model_context_window()},
            **kwargs,
        )

    def _summary_model_name(self) -> str:
        """Model used for conversation summaries.

        ``SPARKY_SUMMARY_MODEL`` wins. Otherwise Gemini "pro" models summarize
        with the matching "flash" model, and every other model summarizes itself.
        """
        override = (os.getenv("SPARKY_SUMMARY_MODEL") or "").strip()
        if override:
            return override
        provider, model = split_model_name(self.config.model_name)
        if provider == GOOGLE_PROVIDER and "pro" in model:
            return f"{provider}:{model.replace('pro', 'flash')}"
        return self.config.model_name

    def initialize_model(
        self,
        langchain_tools: Optional[List[BaseTool]] = None,
        execute_tool_callback: Optional[Any] = None,
        summary_token_threshold: Optional[float] = None,
    ) -> Tuple[Any, Optional[Dict[str, str]]]:
        """Initialize the chat model with optional tool support using a deep agent.

        Args:
            langchain_tools: Optional list of LangChain BaseTool instances
            execute_tool_callback: Optional callback for tool execution (for middleware routing)
            summary_token_threshold: Optional token threshold for summarization (0.0-1.0)

        Returns:
            Tuple of (agent, safe_to_original_mapping)
        """
        try:
            llm = self._create_llm(
                self.config.model_name,
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
                **self._provider_model_kwargs(),
            )

            # Store summary threshold for middleware configuration
            self._summary_token_threshold = summary_token_threshold

            # Build safe_to_original mapping from tool names
            self._safe_to_original = {}
            if langchain_tools:
                if self.provider_name == GOOGLE_PROVIDER:
                    # Gemini rejects parts of JSON Schema other providers accept
                    langchain_tools = (
                        tools_with_gemini_safe_arg_schemas(langchain_tools)
                        or langchain_tools
                    )
                shadowed = sorted(
                    tool.name
                    for tool in langchain_tools
                    if tool.name in DEEP_AGENT_BUILTIN_TOOL_NAMES
                )
                if shadowed:
                    logger.warning(
                        "[langchain_provider] Dropping tools that clash with Deep "
                        "Agents built-ins (the built-in is used instead): %s",
                        shadowed,
                    )
                    langchain_tools = [
                        tool
                        for tool in langchain_tools
                        if tool.name not in DEEP_AGENT_BUILTIN_TOOL_NAMES
                    ]

                # Store original tools for middleware access
                for tool in langchain_tools:
                    self._original_tools[tool.name] = tool
                    # LangChain tools already have safe names, so mapping is 1:1
                    self._safe_to_original[tool.name] = tool.name

                # Wrap tools to route through middleware if callback provided
                if execute_tool_callback:
                    wrapped_tools = [
                        MiddlewareToolWrapper(tool, execute_tool_callback)
                        for tool in langchain_tools
                    ]
                else:
                    wrapped_tools = langchain_tools

                # Store tools and model for later use
                self._wrapped_tools = wrapped_tools
                self._llm = llm
                self._system_messages: List[str] = []

                # Build middleware list
                middleware = []

                if ToolRetryMiddleware is not None:
                    middleware.append(
                        ToolRetryMiddleware(
                            max_retries=2,
                            initial_delay=6.0,
                            backoff_factor=2.0,
                            max_delay=45.0,
                            jitter=True,
                            on_failure="continue",
                        )
                    )

                # Add SummarizationMiddleware if threshold is provided and available
                if (
                    summary_token_threshold is not None
                    and SummarizationMiddleware is not None
                ):
                    summary_model_name = self._summary_model_name()
                    summary_llm = (
                        llm
                        if summary_model_name == self.config.model_name
                        else self._create_llm(summary_model_name)
                    )

                    summarization_middleware = SummarizationMiddleware(
                        model=summary_llm,
                        trigger=("fraction", summary_token_threshold),
                        keep=("fraction", 0.10),
                    )
                    middleware.append(summarization_middleware)
                    logger.info(
                        "[langchain_provider] Added SummarizationMiddleware with trigger at %.1f%% of context",
                        summary_token_threshold * 100,
                    )
                elif summary_token_threshold is not None:
                    logger.warning(
                        "[langchain_provider] SummarizationMiddleware not available. "
                        "Summarization will be disabled. Please upgrade to LangChain 1.0+ for summarization support."
                    )

                # Create a deep agent: sparky's tools plus Deep Agents' built-in
                # file system and `task` sub-agent tools. Middleware passed here is
                # merged by name, so sparky's SummarizationMiddleware (when
                # configured) replaces the Deep Agents default one.
                self.agent = create_deep_agent(
                    model=llm,
                    tools=wrapped_tools,
                    middleware=middleware,
                )

                logger.info(
                    "[langchain_provider] Created deep agent with %d LangChain tools "
                    "and %d custom middleware",
                    len(wrapped_tools),
                    len(middleware),
                )
            else:
                # No tools - just use the LLM directly
                self.model = llm
                logger.info("[langchain_provider] Created model without tools")

            # Store model reference for compatibility
            self.model = llm

            return (
                self.agent if langchain_tools else self.model,
                self._safe_to_original if langchain_tools else None,
            )

        except Exception as e:
            error_traceback = traceback.format_exc()
            logger.warning(
                "Error initializing model '%s': %s: %s",
                self.config.model_name,
                type(e).__name__,
                e,
            )
            logger.warning("Detailed traceback:\n%s", error_traceback)
            if langchain_tools:
                logger.warning(
                    "Available tools at time of error: %s",
                    [tool.name for tool in langchain_tools],
                )
            raise

    async def start_chat(
        self,
        history: Optional[List[Dict[str, Any]]] = None,
        enable_auto_function_calling: bool = False,
        memory: Optional[BaseChatMessageHistory] = None,
    ) -> Any:
        """Start a chat session with LangChain.

        Args:
            history: Optional conversation history (deprecated - use memory instead)
            enable_auto_function_calling: Whether to enable automatic function calling
                (Note: LangChain handles this automatically when tools are bound)
            memory: Optional ChatMessageHistory instance for conversation state

        Returns:
            Memory instance or None
        """
        if self.model is None:
            raise ValueError("Model not initialized. Call initialize_model() first.")

        # Use provided memory or create a buffer memory
        if memory:
            # Wrap custom ChatMessageHistory in ConversationBufferMemory
            self.memory = ConversationBufferMemory(
                chat_memory=memory,
                memory_key="chat_history",
                return_messages=True,
            )
            # Load existing messages from memory
            if hasattr(memory, "aget_messages"):
                existing_messages = await memory.aget_messages()
                # Add existing messages to memory buffer
                if existing_messages:
                    self.memory.chat_memory.add_messages(existing_messages)
        else:
            # Create a simple buffer memory if no custom memory provided
            self.memory = ConversationBufferMemory(
                memory_key="chat_history",
                return_messages=True,
            )
            # If history provided (legacy), convert and add to memory
            if history:
                for msg in history:
                    role = msg.get("role", "user")
                    parts = msg.get("parts", [])
                    content = " ".join(str(p) for p in parts) if parts else ""

                    if role == "user":
                        self.memory.chat_memory.add_user_message(content)
                    elif role == "model":
                        self.memory.chat_memory.add_ai_message(content)
                    elif role == "system":
                        self.memory.chat_memory.add_message(
                            SystemMessage(content=content)
                        )

        # Memory is handled via state in the agent API
        # The agent will use messages from memory when invoking
        return self.memory

    async def send_message(
        self,
        message: str,
        events: Optional[Any] = None,
        executed_tool_calls: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        """Send a message using LangChain agent or model.

        Args:
            message: Message to send
            events: Optional events system for dispatching events
            executed_tool_calls: Optional list to append executed tool calls to

        Returns:
            Agent response (AIMessage-like object with content attribute)
        """
        if self.agent is None and self.model is None:
            raise ValueError("Model not initialized. Call initialize_model() first.")

        # If we have an agent, use it (with tools)
        if self.agent:
            # Create event handler for tool calls if events provided
            callbacks = []
            if events and executed_tool_calls is not None:
                callbacks.append(
                    LangChainEventCallbackHandler(events, executed_tool_calls)
                )

            # Build state for the agent API
            # The agent expects a state dict with "messages" key
            state = {"messages": [HumanMessage(content=message)]}

            # Add existing messages from memory if available
            if self.memory:
                memory_vars = self.memory.load_memory_variables({})
                chat_history = memory_vars.get("chat_history", [])
                if chat_history:
                    # Prepend existing messages
                    state["messages"] = chat_history + state["messages"]

            # Invoke agent with state
            result = await self.agent.ainvoke(
                state,
                config={"callbacks": callbacks} if callbacks else {},
            )

            # Extract response from result
            # The agent returns state with messages; prefer the last AI text,
            # not merely the last message (which can be a ToolMessage).
            response_messages = result.get("messages", [])
            response_text = ""
            if response_messages:
                for candidate in reversed(response_messages):
                    # Prefer AIMessage-like objects with extractable text
                    name = type(candidate).__name__
                    if name in ("HumanMessage", "ToolMessage", "SystemMessage"):
                        continue
                    text = self.extract_text(candidate)
                    if text and text.strip():
                        response_text = text
                        break
                if not response_text:
                    # Fall back to last message even if empty (preserves prior behavior)
                    response_text = self.extract_text(response_messages[-1])
                    if not (response_text or "").strip():
                        logger.warning(
                            "[langchain_provider] Agent returned no text content "
                            "(last message type=%s, total messages=%d)",
                            type(response_messages[-1]).__name__,
                            len(response_messages),
                        )

                # Update memory with all messages from state
                # This ensures summaries and all messages are persisted
                if self.memory and hasattr(self.memory, "chat_memory"):
                    # Get current messages in memory
                    current_messages = (
                        self.memory.chat_memory.messages
                        if hasattr(self.memory.chat_memory, "messages")
                        else []
                    )
                    current_count = len(current_messages)

                    # Add any new messages that aren't in memory yet
                    # Messages are added in order, so we can add from current_count onwards
                    new_messages = response_messages[current_count:]
                    if new_messages:
                        # Use aadd_messages if available (for KnowledgeGraphChatMessageHistory)
                        if hasattr(self.memory.chat_memory, "aadd_messages"):
                            await self.memory.chat_memory.aadd_messages(new_messages)
                        else:
                            self.memory.chat_memory.add_messages(new_messages)

                # Return a mock AIMessage-like object for compatibility
                class AgentResponse:
                    def __init__(self, output: str):
                        self.content = output
                        self.tool_calls = []
                        # Agent already handled all tool calls, so no tool_calls here

                return AgentResponse(response_text)
            else:
                # Fallback if no messages in result
                class AgentResponse:
                    def __init__(self, output: str):
                        self.content = output
                        self.tool_calls = []

                logger.warning("[langchain_provider] Agent result had no messages")
                return AgentResponse("")
        else:
            # No tools - use model directly with memory
            if self.memory:
                # Load history from memory
                memory_vars = self.memory.load_memory_variables({})
                chat_history = memory_vars.get("chat_history", [])
                # Add new user message
                chat_history.append(HumanMessage(content=message))
                # Invoke model
                response = await self.model.ainvoke(chat_history)
                # Save to memory
                self.memory.save_context(
                    {"input": message},
                    {"output": self.extract_text(response)},
                )
                return response
            else:
                # No memory - simple invocation
                response = await self.model.ainvoke([HumanMessage(content=message)])
                return response

    async def generate_content(self, prompt: str) -> str:
        """Generate content from a prompt without chat context.

        Args:
            prompt: Prompt to generate from

        Returns:
            Generated text response
        """
        if self.model is None:
            raise ValueError("Model not initialized. Call initialize_model() first.")

        response = await self.model.ainvoke([HumanMessage(content=prompt)])
        return self.extract_text(response)

    async def generate_content_with_image(
        self, prompt: str, base64_image: str, mime_type: str
    ) -> str:
        """Generate content from a prompt with an image.

        Args:
            prompt: Text prompt
            base64_image: Base64 encoded image
            mime_type: MIME type of the image (e.g., "image/jpeg")

        Returns:
            Generated text response
        """
        if self.model is None:
            raise ValueError("Model not initialized. Call initialize_model() first.")

        # Decode base64 image
        image_bytes = base64.b64decode(base64_image)

        # Create message with image
        # LangChain supports images via message parts

        # For now, use a simple approach - LangChain may need different handling
        # This is a placeholder - may need to adjust based on LangChain's image support
        response = await self.model.ainvoke([HumanMessage(content=prompt)])
        return self.extract_text(response)

    def extract_text(self, response: Any) -> str:
        """Extract text content from a LangChain response.

        Args:
            response: LangChain AIMessage response

        Returns:
            Extracted text
        """
        if hasattr(response, "content"):
            return self._normalize_content(response.content)
        return str(response)

    @staticmethod
    def _normalize_content(content: Any) -> str:
        """Flatten LangChain content parts into plain text."""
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
                    text = part.get("text")
                    if text:
                        parts.append(str(text))
                    elif part.get("type") not in ("text", "thinking", "reasoning"):
                        # Skip binary / metadata-only parts
                        continue
                else:
                    text = getattr(part, "text", None)
                    if text:
                        parts.append(str(text))
            return "\n".join(p for p in parts if p).strip()
        return str(content)

    def get_function_calls(self, response: Any) -> List[Any]:
        """Extract function calls from a LangChain response.

        Args:
            response: LangChain AIMessage response

        Returns:
            List of tool call dictionaries with format: {"name": str, "args": dict, "id": str}
        """
        if hasattr(response, "tool_calls") and response.tool_calls:
            # Convert LangChain ToolCall objects to dicts if needed
            tool_calls = []
            for tc in response.tool_calls:
                if isinstance(tc, dict):
                    tool_calls.append(tc)
                else:
                    # Convert ToolCall object to dict
                    # LangChain ToolCall has: name, args, id attributes
                    tool_calls.append(
                        {
                            "name": getattr(tc, "name", ""),
                            "args": dict(getattr(tc, "args", {})),
                            "id": getattr(tc, "id", ""),
                        }
                    )
            return tool_calls
        return []

    def extract_thinking_text(self, response: Any) -> str:
        """Extract thinking/reasoning text from a LangChain response.

        Args:
            response: LangChain AIMessage response

        Returns:
            Thinking text, or empty string if none
        """
        if not hasattr(response, "content"):
            return ""
        content = response.content
        # Prefer explicit thinking/reasoning parts when content is structured.
        if isinstance(content, list):
            thinking_parts: List[str] = []
            for part in content:
                if isinstance(part, dict) and part.get("type") in (
                    "thinking",
                    "reasoning",
                ):
                    text = part.get("thinking") or part.get("text") or ""
                    if text:
                        thinking_parts.append(str(text))
            if thinking_parts:
                return "\n".join(thinking_parts).strip()
            # Only treat plain content as thinking when there are tool calls.
            if hasattr(response, "tool_calls") and response.tool_calls:
                return self._normalize_content(content)
            return ""
        if hasattr(response, "tool_calls") and response.tool_calls:
            return self._normalize_content(content)
        return ""

    async def handle_tool_calls(
        self,
        response: Any,
        execute_tool_callback: Any,
        events: Any,
        safe_to_original: Dict[str, str],
        task_id: str,
        executed_tool_calls: List[Dict[str, Any]],
        knowledge: Optional[Any] = None,
    ) -> Any:
        """Handle tool calls - not needed when using AgentExecutor.

        AgentExecutor handles tool calling automatically, so this method
        is a no-op when using agents. Kept for interface compatibility.

        Args:
            response: Response from agent executor (already includes tool results)
            execute_tool_callback: Not used with AgentExecutor
            events: Events are handled via callbacks
            safe_to_original: Not used
            task_id: Not used
            executed_tool_calls: Already populated via callbacks
            knowledge: Optional knowledge module

        Returns:
            Response as-is (AgentExecutor already handled tool calls)
        """
        # AgentExecutor handles everything automatically, so just return the response
        return response

    def extract_token_usage(self, response: Any) -> Optional[Dict[str, int]]:
        """Extract token usage information from a LangChain response.

        Args:
            response: LangChain AIMessage response

        Returns:
            Dict with token usage information, or None if not available
        """
        try:
            # Standard LangChain usage (set by every provider integration)
            usage = getattr(response, "usage_metadata", None)
            if usage:
                return {
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                }
            # Older OpenAI-style metadata
            metadata = getattr(response, "response_metadata", None)
            if metadata and "token_usage" in metadata:
                usage = metadata["token_usage"]
                return {
                    "input_tokens": usage.get("prompt_tokens", 0),
                    "output_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                }
        except Exception as e:
            logger.debug("Failed to extract token usage: %s", e)

        return None

    def get_model_context_window(self) -> int:
        """Context window (input tokens) of the configured model.

        Order: explicit ``config.context_window``, ``SPARKY_MODEL_CONTEXT_WINDOW``,
        the LangChain model profile, the Gemini table (Gemini models only), then
        ``DEFAULT_CONTEXT_WINDOW``.
        """
        if self.config.context_window is not None:
            return self.config.context_window

        env_window = (os.getenv("SPARKY_MODEL_CONTEXT_WINDOW") or "").strip()
        if env_window.isdigit() and int(env_window) > 0:
            return int(env_window)

        llm = self.model if self.model is not None else getattr(self, "_llm", None)
        profile = getattr(llm, "profile", None) or {}
        max_input = profile.get("max_input_tokens") if isinstance(profile, dict) else None
        if isinstance(max_input, int) and max_input > 0:
            return max_input

        provider, model = split_model_name(self.config.model_name)
        if provider == GOOGLE_PROVIDER:
            for name, window in GEMINI_CONTEXT_WINDOWS.items():
                if name in model.lower():
                    return window
            return GEMINI_DEFAULT_CONTEXT_WINDOW

        logger.warning(
            "No context window known for model '%s'; defaulting to %d tokens. "
            "Set SPARKY_MODEL_CONTEXT_WINDOW to override.",
            self.config.model_name,
            DEFAULT_CONTEXT_WINDOW,
        )
        return DEFAULT_CONTEXT_WINDOW
