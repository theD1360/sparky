"""Agent orchestrator for coordinating chat interactions across multiple LLM providers."""

import asyncio
import datetime
import logging.handlers
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Coroutine, Dict, List, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from database.database import get_database_manager
from database.repository import KnowledgeRepository
from events import BotEvents
from services import (
    ChatService,
    FileService,
    IdentityService,
    MessageService,
    UserService,
)
from utils.async_util import run_async
from utils.events import Events

from .call_context import current_tool_call
from .checkpointing import ensure_checkpointer_ready, is_postgres_configured
from .context_assembler import ContextAssembler
from .langchain_toolchain import LangChainToolchain
from .logging_config import setup_logging
from .middleware import BaseMiddleware, MiddlewareRegistry, ToolCallContext
from .providers import LLMProvider
from .plan_budget import CURRENT_PLAN_RESEARCH
from .plan_budget import new_turn_state as new_plan_research_state
from .runtime_status import CURRENT_TURN_STATUS
from .tool_registry import ToolResult
from .turn_notes import CURRENT_SPEAKER, CURRENT_TURN

setup_logging()
logger = logging.getLogger(__name__)

RESEARCH_PREFIX = "/research "
RESEARCH_PROMPT_PATH = (
    Path(__file__).resolve().parents[2] / "prompts" / "research_prompt.md"
)
DEFAULT_COMPILE_EVERY_TURNS = 3
COMPILE_COUNTER_TTL_SECONDS = 30 * 24 * 3600
RESEARCH_QUESTION_TAG = "research_question"
_RESEARCH_TAG_RE = re.compile(
    rf"<\s*/?\s*{RESEARCH_QUESTION_TAG}[^<>]*>?", re.IGNORECASE
)
WRITER_DRAIN_TIMEOUT_SECONDS = 5.0
SEED_HISTORY_LIMIT = 50
# User ids that do not identify a person: no persona is read or learned for them.
SYNTHETIC_USER_IDS = frozenset({"agent", "default"})


def _drop_call_ids(callback):
    """Adapt an old-style callback that does not take the call identifiers."""

    async def adapted(*args: Any, **kwargs: Any):
        for key in ("call_id", "parent_call_id", "agent"):
            kwargs.pop(key, None)
        result = callback(*args, **kwargs)
        if asyncio.iscoroutine(result):
            result = await result
        return result

    return adapted


class AgentOrchestrator:
    _last_add_task_time = None
    _turn_speaker: Optional[str] = None  # non-owner speaker of the turn in progress
    _delegate_checked = False  # the first-message delegate check has run
    """Agent orchestrator that coordinates chat interactions with LLM providers.

    This class serves as the orchestration layer, tying together:
    - LLM providers (Gemini, Claude, OpenAI, etc.)
    - Tool execution via MCP toolchain
    - Middleware for message/tool processing
    - Knowledge graph integration
    - Event system for lifecycle hooks
    - Chat history management

    The orchestrator is LLM-agnostic and delegates provider-specific operations
    to the configured LLMProvider implementation.
    """

    # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        provider: LLMProvider,
        # Required services (must be injected via dependency injection)
        message_service: MessageService,
        user_service: UserService,
        file_service: FileService,
        chat_service: ChatService,
        token_service: Any,
        identity_service: Optional[IdentityService] = None,
        middlewares: Optional[List[BaseMiddleware]] = None,
        on_load: Optional[Coroutine] = None,
        on_tool_use: Optional[Coroutine] = None,
        on_tool_result: Optional[Coroutine] = None,
        on_thought: Optional[Coroutine] = None,
        langchain_toolchain: Optional[LangChainToolchain] = None,
        context_assembler: Optional[ContextAssembler] = None,
        checkpointer: Optional[Any] = None,
        redis_client: Optional[Any] = None,
    ):
        """Initialize the agent orchestrator.

        Args:
            provider: LLMProvider instance (required) for handling LLM interactions
            middlewares: List of middleware to apply to messages and tools
            on_load: Deprecated. Use events.subscribe(BotEvents.LOAD, handler) instead.
            on_tool_use: Deprecated. Use events.subscribe(BotEvents.TOOL_USE, handler) instead.
            on_tool_result: Deprecated. Use events.subscribe(BotEvents.TOOL_RESULT, handler) instead.
            on_thought: Deprecated. Use events.subscribe(BotEvents.THOUGHT, handler) instead.
            toolchain: ToolChain instance with available tools.
            context_assembler: Builds the per-turn context block (default ContextAssembler()).
            checkpointer: LangGraph checkpointer for conversation state. Default: the
                Postgres checkpointer when SPARKY_DB_URL is PostgreSQL (resolved in
                start_chat), otherwise an in-process InMemorySaver.
            redis_client: Sync Redis client for the compile-turn counter (default: shared bus client).
            message_service: MessageService instance (required)
            user_service: UserService instance (required)
            identity_service: Unused; identity now comes from the context assembler.
            file_service: FileService instance (required)
            chat_service: ChatService instance (required)
            token_service: TokenUsageService instance (required)
        """
        self._session_id = None  # Will be set in start_chat
        self._chat_id = None  # Will be set in start_chat if provided
        self._event_handlers_registered = (
            False  # Track if event handlers are registered
        )
        self._current_file_id = (
            None  # Temporary storage for file_id during message processing
        )
        # Who sent the message being processed when it is not the web UI
        # (e.g. {"kind": "mcp", "client": "Claude Code"}); stored on the user message.
        self._current_source: Optional[Dict[str, Any]] = None
        # Trust of the current MCP source, resolved once per turn (None: not resolved)
        self._current_source_trusted: Optional[bool] = None
        self._last_add_task_time = None
        self._thread_id: Optional[str] = None  # LangGraph thread (chat id)
        self._user_id: Optional[str] = None
        self._autonomous = False  # worker run: no persona read or learned
        # Set for good once this chat object has handled an MCP-sourced turn: it
        # never writes the self-model again (fail closed, even if the durable
        # marker could not be written).
        self._self_blocked = False
        self._self_store: Optional[Any] = None  # KGStore for the taint marker
        self._loaded_tools: Optional[list] = None  # last tools the agent was built with
        self._chat_started = False
        # Set while the turn waits for the user's approval (``{"actions": [...]}``).
        self.pending_interrupt: Optional[Dict[str, Any]] = None
        # True only for bots whose caller can show an approval request (the chat
        # server). Every other caller (agent tasks, scheduled runs, the terminal CLI)
        # has no approver: a pause is rejected automatically and the agent carries on.
        self.interactive_approvals: bool = False
        self._turn_system_context: Optional[str] = None
        self._turn_speaker: Optional[str] = None  # non-owner speaker of the turn in progress
        self._delegate_checked = False  # the first-message delegate check has run
        self._turn_plan_research: Optional[Dict[str, Any]] = None  # /make-plan research budget state
        self._turn_resumed: bool = False  # the running turn continues after an approval
        self._turn_text: str = ""  # what the user typed in the paused/running turn
        self._turn_query: str = ""
        self._turn_extra_context: Optional[str] = None
        self._history_checked = False  # legacy-history seeding decided for this thread
        self._tools_loaded = False
        self.context_assembler = context_assembler or ContextAssembler()
        self._redis_client = redis_client
        self._local_turns: Dict[str, int] = {}  # fallback when Redis is unavailable
        self._background_tasks: set = set()
        self._writer_queue: Optional[asyncio.Queue] = None
        self._writer_task: Optional[asyncio.Task] = None
        # Postgres checkpointer is async and resolved in start_chat.
        self._checkpointer = checkpointer or (
            None if is_postgres_configured() else InMemorySaver()
        )
        self._agent_checkpointer: Any = None  # checkpointer the agent was built with

        # Initialize event system
        self.events = Events()

        self.provider = provider
        self.langchain_toolchain = langchain_toolchain

        # Fallback message count limit (only used when token limit is disabled)
        # Token budget is the primary mechanism for limiting context
        self.fallback_message_limit = 200  # Reasonable default for count-based fallback

        # Token-based summarization configuration
        # Default to 90% (increased from 85% to reduce aggressive summarization)
        summary_threshold_env = os.getenv("SPARKY_SUMMARY_TOKEN_THRESHOLD")
        if summary_threshold_env:
            try:
                self.summary_token_threshold = float(summary_threshold_env)
                # Clamp between 0.5 and 0.95
                self.summary_token_threshold = max(
                    0.5, min(0.95, self.summary_token_threshold)
                )
                logger.info(
                    "Summary will trigger at %.1f%% of token budget",
                    self.summary_token_threshold * 100,
                )
            except ValueError:
                logger.warning(
                    "Invalid SPARKY_SUMMARY_TOKEN_THRESHOLD value '%s', using default 0.90",
                    summary_threshold_env,
                )
                self.summary_token_threshold = 0.90
        else:
            # Default to 90% threshold to reduce aggressive summarization
            self.summary_token_threshold = 0.90
            logger.info(
                "Using default summary threshold: %.1f%% of token budget",
                self.summary_token_threshold * 100,
            )

        # Warn about deprecated environment variable

        # Token budget configuration
        # Get token budget percentage from environment or use provider's default
        token_budget_env = os.getenv("SPARKY_TOKEN_BUDGET_PERCENT")
        if token_budget_env:
            try:
                token_budget_percent = float(token_budget_env)
                # Clamp between 0.1 and 1.0
                token_budget_percent = max(0.1, min(1.0, token_budget_percent))
                self.provider.config.token_budget_percent = token_budget_percent
                logger.info(
                    "Using token budget: %.1f%% of context window",
                    token_budget_percent * 100,
                )
            except ValueError:
                logger.warning(
                    "Invalid SPARKY_TOKEN_BUDGET_PERCENT value '%s', using default %.1f%%",
                    token_budget_env,
                    self.provider.config.token_budget_percent * 100,
                )

        # Services injected via constructor (required)
        self.message_service = message_service
        self.user_service = user_service
        self.identity_service = identity_service
        self.file_service = file_service
        self.chat_service = chat_service
        self.token_service = token_service
        # The token service must listen on (and emit to) this orchestrator's bus.
        if token_service is not None and hasattr(token_service, "set_events"):
            token_service.set_events(self.events)

        # Keep old callbacks for backward compatibility
        self.on_tool_use = on_tool_use
        self.on_tool_result = on_tool_result
        self.on_thought = on_thought
        self.on_load = on_load

        # If old-style callbacks are provided, automatically subscribe them
        # (they predate the call identifiers, so those are not passed to them)
        if on_tool_use:
            self.events.subscribe(BotEvents.TOOL_USE, _drop_call_ids(on_tool_use))
        if on_tool_result:
            self.events.subscribe(
                BotEvents.TOOL_RESULT, _drop_call_ids(on_tool_result)
            )
        if on_thought:
            self.events.subscribe(BotEvents.THOUGHT, _drop_call_ids(on_thought))
        if on_load:
            self.events.subscribe(BotEvents.LOAD, on_load)

        # Configure the provider
        self.provider.configure()
        # Tools will be loaded asynchronously in start_chat or when needed
        # Initialize model without tools for now (tools added later)
        # Pass summary_token_threshold for SummarizationMiddleware
        self._initialize_agent(None)

        # Initialize the middleware registry (handles all dispatcher creation and routing)

        self.middleware_registry = MiddlewareRegistry(self)

        # Register middlewares using the registry
        if middlewares:
            self.middleware_registry.register_many(middlewares)

        # Expose dispatchers for direct access (backward compatibility)
        self.tool_dispatcher = self.middleware_registry.tool_dispatcher
        self.message_dispatcher = self.middleware_registry.message_dispatcher
        self.response_dispatcher = self.middleware_registry.response_dispatcher

        # Register event handlers for storing messages to the knowledge graph
        # These handlers will save and link messages when events are dispatched
        # Note: _chat_id will be set later in start_chat(), handlers check for it
        self._register_event_handlers()

    def _initialize_agent(self, langchain_tools: Optional[list]) -> None:
        """(Re)build the provider's agent with this orchestrator's checkpointer."""
        if langchain_tools:
            self._loaded_tools = list(langchain_tools)
        self.model, self._safe_to_original = self.provider.initialize_model(
            langchain_tools,
            execute_tool_callback=self.execute_tool_call,
            summary_token_threshold=self.summary_token_threshold,
            checkpointer=self._checkpointer,
        )
        self._agent_checkpointer = self._checkpointer

    def reload_tools(
        self, toolchain: Optional[LangChainToolchain], tools: Optional[list]
    ) -> None:
        """Bind a new toolchain and rebuild the agent (checkpointer and sub-agents kept)."""
        self.langchain_toolchain = toolchain
        self._tools_loaded = False
        if tools:
            self._initialize_agent(tools)
            self._tools_loaded = True

    @property
    def chat_ready(self) -> bool:
        """True once start_chat finished (safe to accept user messages)."""
        return self._chat_started

    async def set_model(self, model_name: str) -> str:
        """Swap the LLM model for this chat session and reinitialize tools.

        Args:
            model_name: New model id (e.g. gemini-2.5-pro)

        Returns:
            The model name that was applied
        """
        self.provider.config.model_name = model_name
        langchain_tools = None
        if self.langchain_toolchain:
            try:
                langchain_tools = await self.langchain_toolchain.get_langchain_tools()
            except Exception as e:
                langchain_tools = self._loaded_tools
                logger.warning(
                    "Failed to load tools during model swap (%s); keeping the "
                    "%d previously loaded tool(s)",
                    e,
                    len(langchain_tools or []),
                )

        self._initialize_agent(langchain_tools)
        if langchain_tools:
            self._tools_loaded = True
        logger.info("Swapped chat model to %s", model_name)
        return model_name

    def add_task(self, instruction: str, metadata: dict | None = None):
        """Add a task to the task queue.

        Args:
            instruction: Task instruction (currently unused, kept for API compatibility)
            metadata: Optional task metadata (currently unused, kept for API compatibility)
        """
        # Implement rate limiting
        if (
            self._last_add_task_time is not None
            and (time.time() - self._last_add_task_time) < 30
        ):
            logger.warning("Rate limiting add_task calls.")
            return

        self._last_add_task_time = time.time()
        # TODO: Implement actual task queuing when needed

        # Dispatch load event synchronously for backward compatibility
        if self.on_load:
            self.on_load(self)

    @property
    def session_id(self) -> Optional[str]:
        """Returns the current session_id, or None if chat hasn't been started."""
        return self._session_id

    def _run_async(self, coro):
        """Helper to run async function from sync context."""
        try:
            # If we're in an async context, create a task
            asyncio.get_running_loop()
            asyncio.create_task(coro)
        except RuntimeError:
            # No event loop running, create a new one
            asyncio.run(coro)

    def _register_event_handlers(self):
        """Register event handlers for storing messages to the knowledge graph.

        This method is called automatically during start_chat() to ensure messages are
        properly stored. It's idempotent - safe to call multiple times.
        """
        # Check if already registered to avoid duplicate subscriptions
        if (
            hasattr(self, "_event_handlers_registered")
            and self._event_handlers_registered
        ):
            logger.debug("Event handlers already registered, skipping")
            return

        # Subscribe async handlers directly - async_dispatch will detect and await them
        self.events.subscribe(BotEvents.MESSAGE_SENT, self._handle_message_sent)
        self.events.subscribe(BotEvents.MESSAGE_RECEIVED, self._handle_message_received)
        self.events.subscribe(BotEvents.TOOL_USE, self._handle_tool_use)
        self.events.subscribe(BotEvents.TOOL_RESULT, self._handle_tool_result)
        self.events.subscribe(BotEvents.THOUGHT, self._handle_thought)

        self._event_handlers_registered = True
        logger.info(
            "Registered event handlers for graph message storage. "
            "Chat ID will be set in start_chat(). Events subscribed: "
            "MESSAGE_SENT=%s, MESSAGE_RECEIVED=%s",
            BotEvents.MESSAGE_SENT,
            BotEvents.MESSAGE_RECEIVED,
        )

    async def _handle_message_sent(self, message: str):
        """Handle MESSAGE_SENT event by saving and linking message."""
        try:
            logger.info(
                "Event handler: MESSAGE_SENT for chat %s, message: %.50s...",
                self._chat_id,
                message,
            )
            await self._save_and_link_message(
                content=message,
                role="user",
                message_type="message",
                file_node_id=getattr(self, "_current_file_id", None),
                source=getattr(self, "_current_source", None),
            )
            logger.info(
                "Successfully saved and linked user message for chat %s",
                self._chat_id,
            )
        except Exception as e:
            logger.error(
                "Error in _handle_message_sent for chat %s: %s",
                self._chat_id,
                e,
                exc_info=True,
            )

    async def _handle_message_received(self, message: str):
        """Handle MESSAGE_RECEIVED event by saving and linking message."""
        try:
            logger.info(
                "Event handler: MESSAGE_RECEIVED for chat %s, message: %.50s...",
                self._chat_id,
                message,
            )
            await self._save_and_link_message(
                content=message,
                role="model",
                message_type="message",
            )
            logger.info(
                "Successfully saved and linked model message for chat %s",
                self._chat_id,
            )
        except Exception as e:
            logger.error(
                "Error in _handle_message_received for chat %s: %s",
                self._chat_id,
                e,
                exc_info=True,
            )

    @staticmethod
    def _call_meta(**ids: Any) -> Dict[str, Any]:
        """The identifiers (and result status) that are set, to store with a row."""
        return {k: v for k, v in ids.items() if v}

    async def _handle_tool_use(
        self,
        tool_name: str,
        args: dict,
        call_id: Optional[str] = None,
        parent_call_id: Optional[str] = None,
        agent: Optional[str] = None,
    ):
        """Persist a TOOL_USE row in the background (never delays the notifier)."""
        self._persist_in_background(
            call_meta=self._call_meta(
                call_id=call_id, parent_call_id=parent_call_id, agent=agent
            ),
            content=f"Using tool: {tool_name} with args: {args}",
            role="model",
            message_type="tool_use",
            tool_name=tool_name,
            tool_args=args,
        )

    async def _handle_tool_result(
        self,
        tool_name: str,
        result: Any,
        status: str = None,
        call_id: Optional[str] = None,
        parent_call_id: Optional[str] = None,
        agent: Optional[str] = None,
    ):
        """Persist a TOOL_RESULT row in the background.

        Args:
            tool_name: Name of the tool that was executed
            result: Result from the tool execution
            status: Status of the tool execution ('success' or 'error'), stored on the row
            call_id, parent_call_id, agent: Identifiers of the call (see call_context)
        """
        self._persist_in_background(
            call_meta=self._call_meta(
                call_id=call_id,
                parent_call_id=parent_call_id,
                agent=agent,
                status=status,
            ),
            content=f"Tool {tool_name} result: {result}",
            role="model",
            message_type="tool_result",
            tool_name=tool_name,
        )

    async def _handle_thought(
        self,
        thought: str,
        parent_call_id: Optional[str] = None,
        agent: Optional[str] = None,
    ):
        """Persist a THOUGHT row in the background."""
        self._persist_in_background(
            call_meta=self._call_meta(parent_call_id=parent_call_id, agent=agent),
            content=thought,
            role="model",
            message_type="thought",
        )

    def _persist_in_background(self, **message: Any) -> None:
        """Queue a message write for the single ordered writer task."""
        task = self._writer_task
        if task is None or task.done():
            self._writer_queue = asyncio.Queue()
            self._writer_task = asyncio.create_task(
                self._writer_loop(self._writer_queue)
            )
        self._writer_queue.put_nowait(message)

    async def _writer_loop(self, queue: "asyncio.Queue") -> None:
        while True:
            message = await queue.get()
            try:
                await self._save_and_link_message(**message)
            except Exception as e:
                logger.error("Background message save failed: %s", e, exc_info=True)
            finally:
                queue.task_done()

    async def aclose(self, timeout: float = WRITER_DRAIN_TIMEOUT_SECONDS) -> None:
        """Stop the background writer and pending background tasks.

        Call when the orchestrator is discarded; it is safe to call more than once.
        """
        try:
            await self._drain_writer(timeout)
        except Exception as e:
            logger.warning("Error draining writer on close: %s", e)
        tasks = [t for t in [self._writer_task, *self._background_tasks] if t]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._writer_task = None
        self._writer_queue = None
        self._background_tasks.clear()

    async def _checked_file_id(self, file_id: Optional[str]) -> Optional[str]:
        """The attachment id of a message, only when it is the speaker's own (a document of
        theirs, or a legacy file of one of their chats); otherwise None, so another user's
        file is never linked to the message or read. A chat attachment sent in this chat is
        added to the chat's scope, so ``search_documents`` finds it here. Never raises."""
        if not file_id:
            return None
        try:
            from knowledge_graph.attachments import is_document_id, owned_file_id
            from knowledge_graph.store import KGStore

            repository = getattr(self.file_service, "repository", None) or getattr(
                self.chat_service, "repository", None
            )
            if repository is None:
                return None
            store = KGStore(repository.db_manager)
            ok = await owned_file_id(repository, store, self._user_id, file_id)
            if ok and is_document_id(ok) and self._chat_id:
                import uuid

                await store.add_document_chat(
                    str(self._user_id), uuid.UUID(ok), str(self._chat_id).split(":task:", 1)[0]
                )
            return ok
        except Exception:
            logger.warning("could not check the message attachment", exc_info=True)
            return None

    async def _drain_writer(
        self, timeout: float = WRITER_DRAIN_TIMEOUT_SECONDS
    ) -> None:
        """Wait (bounded) until queued tool/thought rows are written."""
        queue = self._writer_queue
        if queue is None:
            return
        try:
            await asyncio.wait_for(queue.join(), timeout)
        except asyncio.TimeoutError:
            logger.warning(
                "Timed out after %.1fs waiting for %d queued message write(s)",
                timeout,
                queue.qsize(),
            )

    def get_effective_token_budget(self) -> int:
        """Get the effective token budget based on model's context window and configured percentage.

        Returns:
            Effective token budget in tokens
        """
        context_window = self.provider.get_model_context_window()
        effective_budget = int(
            context_window * self.provider.config.token_budget_percent
        )
        logger.debug(
            "Token budget: %d tokens (%.1f%% of %d)",
            effective_budget,
            self.provider.config.token_budget_percent * 100,
            context_window,
        )
        return effective_budget

    async def list_prompts(self):
        """List available prompts from the toolchain.

        Returns:
            List of (server_name, prompt_name) tuples
        """
        if not self.langchain_toolchain:
            return []
        return await self.langchain_toolchain.list_prompts()

    async def get_prompt(self, name: str, arguments: Optional[dict] = None):
        """Get and render a prompt by name.

        Args:
            name: Prompt name (format: "server_name:prompt_name" or just "prompt_name")
            arguments: Optional arguments for the prompt

        Returns:
            Rendered prompt text
        """
        if not self.langchain_toolchain:
            raise ValueError("No toolchain available for prompts")

        # Parse server_name:prompt_name format or try all servers
        if ":" in name:
            server_name, prompt_name = name.split(":", 1)
        else:
            # Try to find prompt in any server
            prompts = await self.langchain_toolchain.list_prompts()
            for srv_name, prompt_name in prompts:
                if prompt_name == name:
                    server_name = srv_name
                    break
            else:
                raise ValueError(f"Prompt '{name}' not found in any server")
            prompt_name = name

        return await self.langchain_toolchain.get_prompt(
            server_name, prompt_name, arguments or {}
        )

    async def list_resources(self):
        """List available resources from the toolchain.

        Returns:
            List of (server_name, resource_uri) tuples
        """
        if not self.langchain_toolchain:
            return []
        return await self.langchain_toolchain.list_resources()

    async def read_resource(self, uri: str):
        """Read a resource by URI.

        Args:
            uri: Resource URI

        Returns:
            Resource content as string
        """
        if not self.langchain_toolchain:
            raise ValueError("No toolchain available for resources")
        return await self.langchain_toolchain.read_resource(uri)

    async def _save_and_link_message(
        self,
        content: str,
        role: str,
        internal: bool = False,
        message_type: str = "message",
        tool_name: Optional[str] = None,
        tool_args: Optional[dict] = None,
        file_node_id: Optional[str] = None,
        source: Optional[Dict[str, Any]] = None,
        call_meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Save a message and link it to the current chat.

        This ensures the order: create message, then link to chat.

        Args:
            content: The message content
            role: The role of the speaker (e.g., 'user', 'model')
            internal: Whether this is an internal/system message
            message_type: The type of message
            tool_name: Optional tool name for tool_use and tool_result messages
            tool_args: Optional tool arguments for tool_use messages
            file_node_id: Optional file node ID for attachments
            call_meta: Optional call identifiers and result status stored on the row
        """
        logger.info(
            "_save_and_link_message called: role=%s, chat_id=%s, internal=%s, message_type=%s",
            role,
            self._chat_id,
            internal,
            message_type,
        )
        # Step 1: Create message (agnostic of chat)
        message_node_id = await self.message_service.save_message(
            content=content,
            role=role,
            internal=internal,
            message_type=message_type,
            tool_name=tool_name,
            tool_args=tool_args,
            file_node_id=file_node_id,
            source=source,
            **({"call_meta": call_meta} if call_meta else {}),
        )

        # Step 2: Link message to chat if chat_id is available
        if message_node_id and self._chat_id:
            try:
                linked = await self.chat_service.link_message(
                    chat_id=self._chat_id,
                    message_node_id=message_node_id,
                )
                if not linked:
                    logger.warning(
                        "Failed to link message %s to chat %s",
                        message_node_id,
                        self._chat_id,
                    )
            except Exception as e:
                logger.error(
                    "Error linking message %s to chat %s: %s",
                    message_node_id,
                    self._chat_id,
                    e,
                    exc_info=True,
                )
        elif message_node_id and not self._chat_id:
            logger.warning(
                "Message %s created but no chat_id available to link it",
                message_node_id,
            )

    async def _add_message_with_chat_node(
        self,
        message: str,
        role: str = "user",
        internal: bool = False,
        message_type: str = "message",
        tool_name: Optional[str] = None,
        tool_args: Optional[dict] = None,
        file_node_id: Optional[str] = None,
    ) -> None:
        """Create a corresponding ChatMessage node in the knowledge graph.

        DEPRECATED: This method is kept for backward compatibility but delegates
        to _save_and_link_message.

        Args:
            message: The message content
            role: The role of the speaker (e.g., 'user', 'model')
            internal: Whether this is an internal/system message that shouldn't be displayed to users
            message_type: The type of message (e.g., 'message', 'tool_use', 'tool_result', 'thought', 'summary', 'internal')
            tool_name: Optional tool name for tool_use and tool_result messages
            tool_args: Optional tool arguments for tool_use messages
            file_node_id: Optional file node ID for attachments
        """
        await self._save_and_link_message(
            content=message,
            role=role,
            internal=internal,
            message_type=message_type,
            tool_name=tool_name,
            tool_args=tool_args,
            file_node_id=file_node_id,
        )

    async def start_chat(
        self,
        history: Optional[list] = None,
        user_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_name: Optional[str] = None,
        thread_id: Optional[str] = None,
        autonomous: bool = False,
    ):
        """Asynchronously initializes the chat.


        Args:
            history: Optional initial chat history
            user_id: User identifier for this chat. If None, uses 'default'.
            chat_id: Optional chat identifier. If provided, creates a Chat node.
            chat_name: Optional chat name. Used when creating a Chat node.
            thread_id: LangGraph thread override (default: the chat id). Worker
                runs use their own thread so they never write into the live chat
                conversation.
            autonomous: Worker run: no persona is read for, or learned from, it.
        """
        # Store chat_id for linking messages to the chat node
        self._chat_id = chat_id
        # Session identifier (chat id when there is one)
        self._session_id = (
            chat_id
            if chat_id
            else f"{user_id}:{datetime.datetime.utcnow().strftime('%Y%m%d-%H%M%S')}"
        )
        # LangGraph thread: one per chat unless overridden
        self._thread_id = thread_id or self._session_id
        self._autonomous = autonomous

        # Use provided user_id or default
        if not user_id:
            user_id = "default"
            logger.info("No user_id provided, using default")
        else:
            logger.info("Starting chat with user_id: %s", user_id)
        self._user_id = user_id

        # Verify user exists and get user node
        try:

            user_node = await self.user_service.get_user(user_id)
            if not user_node:
                logger.warning(
                    "User %s not found in knowledge graph; creating placeholder user node",
                    user_id,
                )
                try:
                    await self.user_service.create_user(
                        user_id=user_id,
                        username=user_id,
                    )
                    user_node = await self.user_service.get_user(user_id)
                except Exception as create_exc:
                    logger.warning(
                        "Could not create placeholder user node for %s: %s",
                        user_id,
                        create_exc,
                    )

            if user_node:
                logger.debug("Retrieved user node for user %s", user_id)

            # Get or create Chat node if chat_id is provided (even without a graph user)
            if chat_id:
                display_name = chat_name or f"Chat {chat_id[:8]}"
                chat_node = await self.chat_service.get_or_create_chat(
                    chat_id=chat_id,
                    chat_name=display_name,
                    user_id=user_id,
                )

                if chat_node:
                    logger.info(
                        "Got or created Chat node %s for user %s", chat_id, user_id
                    )
                    if user_node:
                        link_success = await self.chat_service.link_chat(
                            chat_id=chat_id, user_id=user_id
                        )
                        if not link_success:
                            logger.warning(
                                "Failed to link chat %s to user %s", chat_id, user_id
                            )
                else:
                    logger.warning("Failed to get or create chat node %s", chat_id)

        except PermissionError:
            raise
        except Exception as e:
            logger.error(
                "Failed to create session/user/chat nodes or edges: %s",
                e,
                exc_info=True,
            )

        # Conversation state lives in the LangGraph checkpointer (Postgres when
        # configured). Identity comes from the per-turn context block, so nothing
        # is written to the chat here.
        if self._checkpointer is None:
            self._checkpointer = await ensure_checkpointer_ready()

        langchain_tools = None
        if self.langchain_toolchain and not self._tools_loaded:
            try:
                langchain_tools = await self.langchain_toolchain.get_langchain_tools()
            except Exception as e:
                logger.warning("Failed to load tools: %s", e)

        # Rebuild the agent when tools arrived or it has no checkpointer yet.
        if langchain_tools or self._agent_checkpointer is not self._checkpointer:
            self._initialize_agent(langchain_tools)
            if langchain_tools:
                self._tools_loaded = True

        await self.provider.start_chat()
        self._chat_started = True

        # Dispatch chat started event
        await self.events.async_dispatch(BotEvents.CHAT_STARTED, None)

    async def execute_tool_call(self, tool_name: str, tool_args: dict) -> ToolResult:
        """
        Executes a tool call through the middleware dispatcher.
        NOTE: DO NOT SHIM TOOL CALLS HERE. ALL TOOL CALLS SHOULD BE HANDLED BY THE ToolDispatcher!

        Dispatches TOOL_USE / TOOL_RESULT here (not via LangChain callbacks) so the UI
        receives live progress when create_agent runs wrapped tools.
        """
        import json

        safe_args = tool_args if isinstance(tool_args, dict) else {"input": tool_args}
        logger.info(
            "Executing tool %s with args keys=%s", tool_name, list(safe_args.keys())
        )
        identity = current_tool_call.get()
        ids = identity.event_kwargs() if identity else {}
        await self.events.async_dispatch(
            BotEvents.TOOL_USE, tool_name, safe_args, **ids
        )

        context = ToolCallContext(
            tool_name=tool_name, tool_args=safe_args, bot_instance=self
        )

        result = await self.tool_dispatcher.dispatch(context)

        if result.status == "error":
            result_payload: Any = result.message or "Tool execution failed"
            status = "error"
        else:
            result_payload = result.result
            status = "success"

        if not isinstance(result_payload, str):
            try:
                result_payload = json.dumps(result_payload, default=str)
            except Exception:
                result_payload = str(result_payload)

        await self.events.async_dispatch(
            BotEvents.TOOL_RESULT, tool_name, result_payload, status, **ids
        )
        logger.info("Tool %s finished with status=%s", tool_name, status)
        return result

    @staticmethod
    def _parse_research(message: str) -> Optional[str]:
        """The question of a ``/research <question>`` message, else None."""
        stripped = message.lstrip()
        if stripped[: len(RESEARCH_PREFIX)].lower() == RESEARCH_PREFIX:
            question = stripped[len(RESEARCH_PREFIX) :].strip()
            return question or None
        return None

    @staticmethod
    def _research_prompt(question: str) -> str:
        template = RESEARCH_PROMPT_PATH.read_text(encoding="utf-8")
        # The prompt wraps the question in <research_question> tags (the graph
        # compiler extracts it); a tag typed by the user must not close it early.
        previous = None
        while previous != question:  # removing a tag can join the halves of another
            previous = question
            question = _RESEARCH_TAG_RE.sub(" ", question)
        question = question.strip()
        return template.replace("{question}", question)

    def _skills_scope(self) -> Optional[tuple]:
        """``(user_id, True)`` for a scheduled run owned by a real user, else None."""
        if not getattr(getattr(self.provider, "config", None), "unattended", False):
            return None
        user_id = self._user_id
        if not user_id or user_id in SYNTHETIC_USER_IDS:
            return None
        return (user_id, True)

    def _context_user_id(self) -> Optional[str]:
        """Real user id of this chat, None for synthetic users (no persona)."""
        if self._autonomous or not self._user_id or self._user_id in SYNTHETIC_USER_IDS:
            return None
        return self._user_id

    def _plan_owner_id(self) -> Optional[str]:
        """The user whose plan this chat may run, even in an unattended run (``CURRENT_PLAN_USER``):
        the chat's own user unless it is synthetic."""
        return self._user_id if self._user_id and self._user_id not in SYNTHETIC_USER_IDS else None

    def _plan_context_kwargs(self) -> Dict[str, Any]:
        """``plan_user_id`` for ``ContextAssembler.assemble`` when the run has no context user (an unattended
        run) but has a plan owner; nothing otherwise, as the assembler uses the context user for the plan."""
        if self._context_user_id():
            return {}
        owner = self._plan_owner_id()
        return {"plan_user_id": owner} if owner else {}

    async def _chat_speaker(self, first_message: Optional[str] = None) -> Optional[str]:
        """Who is talking in this chat when it is not the account owner (set per
        chat by the owner, or a delegate the chat's first message introduced), else
        None. Never raises.

        ``first_message`` is the user's message of the turn about to start: when the
        chat has no earlier message at all, a narrow deterministic check of it flags
        the chat as a delegate chat before anything is compiled. It runs once per
        chat, on that first message only; nothing typed later sets (or clears) it."""
        try:
            store = self._get_self_store()
            speaker = await store.chat_speaker(self._thread_id)
            if speaker or first_message is None or self._delegate_checked:
                return speaker
            self._delegate_checked = True
            from knowledge_graph.schema import DELEGATE_GENERIC_NAME, detect_delegate_opening

            name = detect_delegate_opening(first_message)
            if name is None:
                return None
            if await self.provider.get_thread_messages(self._thread_id):
                return None
            if await self.message_service.get_history_for_seed(self._chat_id, limit=1):
                return None
            await store.mark_chat_delegate(
                self._thread_id, None if name == DELEGATE_GENERIC_NAME else name,
                via="opening",
            )
            return await store.chat_speaker(self._thread_id)
        except Exception:
            logger.debug("Could not read the chat speaker", exc_info=True)
            return None

    def _runtime_facts(self, mode: str = "chat") -> Dict[str, Any]:
        """Facts the code knows for certain about this turn (the "Runtime" lines of
        the context block): the model id serving it, the backend mode, whether shell
        commands need approval. Never raises; unknown values are left out."""
        try:
            from .agent_runtime import (
                BACKEND_SHELL,
                agent_backend_mode,
                build_interrupt_on,
            )

            config = getattr(self.provider, "config", None)
            unattended = bool(getattr(config, "unattended", False))
            backend = getattr(config, "backend_mode", None) or agent_backend_mode()
            if unattended and backend == BACKEND_SHELL:
                backend = "filesystem"  # an unattended run never gets the shell
            model = getattr(config, "model_name", None)
            return {
                "model": model if isinstance(model, str) else None,
                "backend": backend,
                "shell_approval": build_interrupt_on(backend, unattended) is not None,
                # A chat someone is in, not a scheduled, autonomous or research run: only
                # these are pointed at the generated "How I work" sheet.
                "live_chat": not (unattended or self._autonomous or mode == "research"),
            }
        except Exception:
            logger.debug("Could not determine runtime facts", exc_info=True)
            return {}

    def _get_self_store(self) -> Any:
        if self._self_store is None:
            from knowledge_graph.store import KGStore

            self._self_store = KGStore(get_database_manager())
        return self._self_store

    def _is_mcp_source(self) -> bool:
        """An MCP-sourced turn that is not from a trusted client (see
        ``sparky.mcp_trust``); a trusted one counts like a live chat turn."""
        from .mcp_trust import is_untrusted_mcp_source

        return is_untrusted_mcp_source(
            self._current_source,
            trusted=getattr(self, "_current_source_trusted", None),
        )

    async def _set_current_source(self, source: Optional[Dict[str, Any]]) -> None:
        """Set this turn's source and resolve, once, whether an MCP client may teach
        Sparky for this user (env override or the user's per-app setting). Re-derived
        from the user id and client id, never from the source's own ``trusted`` field."""
        self._current_source = source
        self._current_source_trusted = None
        from .mcp_trust import is_mcp_source, mcp_client_can_teach

        if is_mcp_source(source):
            client_id = source.get("client_id")
            self._current_source_trusted = (
                await mcp_client_can_teach(self._context_user_id(), client_id)
                if isinstance(client_id, str) and client_id
                else False
            )

    def _self_writes_allowed(self) -> bool:
        """May ``remember(about="self")`` or ``reflect`` write during this turn? Only
        an attended chat turn of a real user that is not MCP-sourced (the thread's
        durable taint marker is checked again by the writer; a research run is
        refused through ``CURRENT_RESEARCH_TURN``)."""
        config = getattr(self.provider, "config", None)
        return bool(
            not self._autonomous
            and not self._self_blocked
            and not self._is_mcp_source()
            and not getattr(config, "unattended", False)
            and self._context_user_id()
        )

    def _turn_status(self, mode: str) -> Any:
        """The source of the per-model-call "Your status" lines for this turn (see
        ``sparky.runtime_status``). Never raises; None leaves the block out."""
        try:
            from .runtime_status import (
                KIND_LIVE,
                KIND_RESEARCH,
                KIND_RESTRICTED,
                KIND_UNATTENDED,
                TurnStatus,
            )

            config = getattr(self.provider, "config", None)
            model = getattr(config, "model_name", None)
            if mode == "research":
                kind = KIND_RESEARCH
            elif self._autonomous or getattr(config, "unattended", False):
                kind = KIND_UNATTENDED
            elif not self._self_writes_allowed():
                kind = KIND_RESTRICTED
            else:
                kind = KIND_LIVE
            return TurnStatus(
                kind=kind,
                model=model if isinstance(model, str) else None,
                user_id=self._context_user_id(),
                thread_id=self._thread_id,
                store_getter=self._get_self_store,
            )
        except Exception:
            logger.debug("Could not build the turn status", exc_info=True)
            return None

    async def _taint_self_evidence(self) -> None:
        """An MCP-sourced turn: the thread never contributes self-model evidence.

        Blocks self writes for this chat object first, then records the marker
        durably in Postgres (Redis without a TTL is only the fallback). Never
        raises; if neither store takes the marker the block still holds here and
        the compiler, which cannot read a marker, is the remaining line.
        """
        self._self_blocked = True
        try:
            await self._get_self_store().mark_thread_tainted(self._thread_id, "mcp")
            return
        except Exception as e:
            logger.error(
                "Could not durably mark thread %s as MCP-sourced (%s); trying Redis",
                self._thread_id, e,
            )
        try:
            from knowledge_graph.self_model import SELF_TAINT_KEY_PREFIX

            await asyncio.to_thread(
                self._get_redis().set,
                f"{SELF_TAINT_KEY_PREFIX}{self._thread_id}",
                "mcp",
            )
        except Exception as e:
            logger.error(
                "Could not mark thread %s as MCP-sourced anywhere: %s; self writes "
                "stay blocked for this chat",
                self._thread_id, e,
            )

    async def _seed_messages(self) -> Optional[List[Any]]:
        """Prior chat text for a thread that has no checkpoint yet (legacy chats).

        Checked on the first turn only; returns None once it has been decided.
        """
        if self._history_checked:
            return None
        try:
            existing = await self.provider.get_thread_messages(self._thread_id)
            if existing:
                self._history_checked = True
                return None
            history = await self.message_service.get_history_for_seed(
                self._chat_id, limit=SEED_HISTORY_LIMIT
            )
        except Exception as e:
            logger.warning("Could not check legacy history for seeding: %s", e)
            return None
        messages: List[Any] = []
        for item in history:
            if item["role"] == "model":
                messages.append(AIMessage(content=item["content"]))
            else:
                messages.append(HumanMessage(content=item["content"]))
        return messages or None

    async def send_message(
        self,
        message: str,
        task_id: Optional[str] = None,
        file_id: Optional[str] = None,
        *,
        extra_system_context: Optional[str] = None,
        source: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Send a message and get a response.

        Args:
            message: The message text to send. ``/research <question>`` runs the
                agent in research mode.
            task_id: Optional task identifier
            file_id: Optional file node ID if message has an attachment
            extra_system_context: Extra text added to this turn's system context
                (not stored in the conversation)
            source: Who sent the message when it is not the web UI, e.g.
                ``{"kind": "mcp", "client": "Claude Code"}``; saved on the user message

        Note: This can be cancelled via asyncio.Task.cancel() from outside.
        Raises asyncio.CancelledError if cancelled.
        """
        if not self._chat_started:
            raise ValueError("Chat not initialized - call start_chat() first")

        stored = False  # the user's message reached the chat history
        seed_messages = None
        try:
            # Who is talking, fixed for the whole turn and stamped on its human message.
            self._turn_speaker = await self._chat_speaker(message)
            # Rows of a cancelled earlier turn may still be queued; write them now so
            # they cannot land after this turn's user row.
            await self._drain_writer()

            # Store file_id temporarily for use by event handlers
            self._current_file_id = await self._checked_file_id(file_id)
            await self._set_current_source(source)
            if self._is_mcp_source():  # untrusted MCP client only (sparky.mcp_trust)
                await self._taint_self_evidence()

            # Research mode is decided before middlewares so `/research` is not
            # mistaken for an MCP prompt command.
            research_question = self._parse_research(message)
            mode = "research" if research_question is not None else "chat"

            # Process message through middleware chain
            message_context = await self.message_dispatcher.dispatch(
                research_question if research_question is not None else message
            )

            # Check if middleware wants to skip model and provide direct response
            if message_context.skip_model:
                if message_context.response:
                    return message_context.response
                else:
                    logger.warning(
                        "Middleware set skip_model=True but provided no response"
                    )

            # Use modified message if middleware changed it, otherwise use original
            processed_message = message_context.modified_message or message_context.message
            context_query = processed_message
            if research_question is not None:
                processed_message = self._research_prompt(processed_message)

            # Prior chat text for chats that predate checkpoints. Read before the new
            # message is saved so it is not included twice.
            seed_messages = await self._seed_messages()

            # Dispatch message sent event WITH ORIGINAL MESSAGE (for storage)
            # The processed_message goes to LLM, but we save the original to keep history clean
            logger.info(
                "Dispatching MESSAGE_SENT event for chat %s, message: %.50s..., handlers registered: %s",
                self._chat_id,
                message,
                self._event_handlers_registered,
            )
            await self.events.async_dispatch(BotEvents.MESSAGE_SENT, message)
            stored = True
            pinned_skills = list(getattr(message_context, "pinned_skills", None) or [])
            await self._announce_pinned_skills(pinned_skills)

            executed_tool_calls = []

            # Small per-turn context block (directives, persona, relevant knowledge).
            # The assembler never raises and is time-bounded.
            system_context = await self.context_assembler.assemble(
                self._context_user_id(),
                context_query,
                extra_system_context=extra_system_context,
                thread_id=self._thread_id,
                runtime={**self._runtime_facts(mode), "speaker": self._turn_speaker},
                **self._plan_context_kwargs(),
            )
        except (Exception, asyncio.CancelledError) as exc:
            # Cancelled or failed before the graph saw the message: the thread must still
            # learn that the user asked, and why there is no reply.
            await self.record_unstarted_turn(
                message,
                exc,
                stored=stored,
                file_id=file_id,
                source=source,
                seed_messages=seed_messages,
            )
            raise

        logger.debug(
            "Turn system context for thread %s: %d chars", self._thread_id, len(system_context)
        )
        self.pending_interrupt = None
        self._turn_system_context = system_context
        self._turn_resumed = False
        # a /make-plan turn gets a research budget before save_plan (sparky.plan_budget)
        self._turn_plan_research = (
            new_plan_research_state() if getattr(message_context, "make_plan", False) else None
        )
        self._turn_text = research_question if research_question is not None else message
        self._turn_query = context_query
        self._turn_extra_context = extra_system_context
        return await self._run_provider_turn(
            mode,
            lambda: self.provider.send_message(
                processed_message,
                events=self.events,
                executed_tool_calls=executed_tool_calls,
                thread_id=self._thread_id,
                system_context=system_context,
                **({"seed_messages": seed_messages} if seed_messages else {}),
                **({"pinned_skills": pinned_skills} if pinned_skills else {}),
            ),
        )

    async def _announce_pinned_skills(self, names: List[str]) -> None:
        """Show each skill the user pinned in the turn's tool list ("Used skill: name").

        A pinned skill is added to the conversation without a tool call, so the chat gets
        a ``use_skill`` step (use + result events, saved like any tool step) instead.
        """
        for name in names:
            call_id = f"skill-{uuid.uuid4().hex[:12]}"
            args = {"name": name, "pinned": True}
            await self.events.async_dispatch(
                BotEvents.TOOL_USE, "use_skill", args, call_id=call_id
            )
            await self.events.async_dispatch(
                BotEvents.TOOL_RESULT,
                "use_skill",
                f"Pinned the skill '{name}' for this message",
                "success",
                call_id=call_id,
            )

    async def record_unstarted_turn(
        self,
        message: str,
        exc: BaseException,
        *,
        stored: bool = False,
        file_id: Optional[str] = None,
        source: Optional[Dict[str, Any]] = None,
        seed_messages: Optional[List[Any]] = None,
    ) -> None:
        """A turn ended before the model call began (cancelled or failed while the chat
        was getting ready): keep the user's message in the chat history and in the agent's
        thread, with a note on why there is no reply. Never raises."""
        control = CURRENT_TURN.get()
        if control is not None and control.leaves_no_trace:
            return  # the chat is being deleted: it must not get a message or a note
        try:
            if not stored:
                # Prior chat text of a chat that predates checkpoints: read before the
                # message is saved so it is not included twice.
                seed_messages = await self._seed_messages()
                self._current_file_id = await self._checked_file_id(file_id)
                self._current_source = source
                self._current_source_trusted = None
                await self.events.async_dispatch(BotEvents.MESSAGE_SENT, message)
            record = getattr(self.provider, "record_unstarted_turn", None)
            if record is not None:
                speaker_token = CURRENT_SPEAKER.set(self._turn_speaker)
                try:
                    await record(self._thread_id, message, exc, seed_messages)
                finally:
                    CURRENT_SPEAKER.reset(speaker_token)
            await self._drain_writer()
        except BaseException as inner:  # noqa: BLE001
            if isinstance(inner, (KeyboardInterrupt, SystemExit)):
                raise
            logger.warning("Could not record the unstarted turn: %s", inner)
        finally:
            self._current_file_id = None
            self._current_source = None
            self._current_source_trusted = None

    async def _run_provider_turn(self, mode: str, call: Any) -> str:
        """Run ``call`` (a provider turn or resume) with the turn's ContextVars set, then
        finish the turn: events, token usage and the background compile."""
        from knowledge_graph.recall import (
            CURRENT_REFLECTIONS,
            CURRENT_RESEARCH_TURN,
            CURRENT_SELF_WRITES_OK,
            CURRENT_THREAD_ID,
            CURRENT_USER_ID,
            CURRENT_USER_TEXT,
        )
        from .skills.backends import SKILLS_SCOPE

        # The memory tools read the asking user from this ContextVar (set for the
        # duration of the turn only; None for autonomous runs: domain-only search).
        user_token = CURRENT_USER_ID.set(self._context_user_id())
        # A scheduled run has no user above, but may use that user's skills marked "allow in
        # scheduled tasks": the skills backends read the owner from this (None otherwise).
        skills_token = SKILLS_SCOPE.set(self._skills_scope())
        # A plan run syncs its progress to its owner's plan even when nothing else may know the
        # owner (an autonomous run): this is the only thing the id is used for.
        from knowledge_graph.plans import CURRENT_PLAN_USER

        plan_user_token = CURRENT_PLAN_USER.set(self._plan_owner_id())
        # What the user typed this turn (never attachments or tool output): the
        # `remember` tool only stores what this text supports.
        thread_token = CURRENT_THREAD_ID.set(self._thread_id)
        text_token = CURRENT_USER_TEXT.set(self._turn_text)
        # Set explicitly per top-level turn (the default is False): only an
        # attended, non-MCP turn may write self notes.
        self_token = CURRENT_SELF_WRITES_OK.set(self._self_writes_allowed())
        # A research run never writes the self-model (``remember(about="self")``,
        # ``reflect``); findings are not affected.
        research_token = CURRENT_RESEARCH_TURN.set(mode == "research")
        reflections_token = CURRENT_REFLECTIONS.set({"new": 0})
        speaker_token = CURRENT_SPEAKER.set(self._turn_speaker)
        status_token = CURRENT_TURN_STATUS.set(self._turn_status(mode))
        research_budget_token = CURRENT_PLAN_RESEARCH.set(getattr(self, "_turn_plan_research", None))
        try:
            response = await call()
            response = await self._reject_pauses(response)
        except Exception as e:
            # The provider rolled the thread back, so the failed turn left nothing
            # behind. No retry (it would add a message the user never wrote), no
            # compile, and the seed (if any) stays pending. The chat server turns
            # the exception into an error frame.
            logger.error("Message failed: %s", e, exc_info=True)
            await self._drain_writer()
            self._current_file_id = None
            self._current_source = None
            self._current_source_trusted = None
            raise
        finally:
            CURRENT_USER_ID.reset(user_token)
            SKILLS_SCOPE.reset(skills_token)
            CURRENT_PLAN_USER.reset(plan_user_token)
            CURRENT_USER_TEXT.reset(text_token)
            CURRENT_THREAD_ID.reset(thread_token)
            CURRENT_SELF_WRITES_OK.reset(self_token)
            CURRENT_RESEARCH_TURN.reset(research_token)
            CURRENT_REFLECTIONS.reset(reflections_token)
            CURRENT_SPEAKER.reset(speaker_token)
            CURRENT_TURN_STATUS.reset(status_token)
            CURRENT_PLAN_RESEARCH.reset(research_budget_token)
        self._history_checked = True

        # Tool/thought rows are written in the background; wait (bounded) for them
        # so they precede the answer in the history and survive a page refresh.
        await self._drain_writer()

        interrupt = getattr(response, "interrupt", None)
        if interrupt:
            # Paused for the user's approval: the turn is not over (no reply to store,
            # nothing to compile). ``resume_approval`` / ``abandon_approval`` end it.
            token_usage = self.token_service.extract_actual_usage(response)
            if token_usage:
                await self.token_service.emit_usage(token_usage)
            self.pending_interrupt = interrupt
            return ""

        text = self.provider.extract_text(response)

        # Dispatch message received event
        logger.info(
            "Dispatching MESSAGE_RECEIVED event for chat %s, response: %.50s..., handlers registered: %s",
            self._chat_id,
            text,
            self._event_handlers_registered,
        )
        await self.events.async_dispatch(BotEvents.MESSAGE_RECEIVED, text)

        # Extract and dispatch token usage
        token_usage = self.token_service.extract_actual_usage(response)
        if token_usage:
            await self.token_service.emit_usage(token_usage)

        # Hand the thread to the background graph compiler when due. Never awaited
        # on the response path.
        self._schedule_compile(response, mode)
        # The runtime's grounding record of this turn, also off the response path.
        self._schedule_grounding(response, text, mode)

        # Clear file_id after processing
        self._current_file_id = None
        self._current_source = None
        self._current_source_trusted = None

        return text

    async def _reject_pauses(self, response: Any) -> Any:
        """Without an approver, reject every approval pause so the agent carries on.

        The agent sees "No approver available" as the command's result and reports it;
        no thread is left paused. A runaway loop of requests is closed and fails.
        """
        from .agent_runtime import MAX_AUTO_REJECTS, NO_APPROVER_MESSAGE

        rejects = 0
        while getattr(response, "interrupt", None) and not self.interactive_approvals:
            interrupt = response.interrupt
            if rejects >= MAX_AUTO_REJECTS:
                await self.provider.abandon_pending(self._thread_id, NO_APPROVER_MESSAGE)
                raise RuntimeError("too many rejected approval requests")
            rejects += 1
            actions = interrupt.get("actions") or [{}]
            logger.warning(
                "Rejecting %d command approval(s) of chat %s: %s",
                len(actions),
                self._chat_id,
                NO_APPROVER_MESSAGE,
            )
            response = await self.provider.resume_message(
                [{"type": "reject", "message": NO_APPROVER_MESSAGE} for _ in actions],
                events=self.events,
                executed_tool_calls=[],
                thread_id=self._thread_id,
                system_context=self._turn_system_context,
                anchor=interrupt.get("anchor"),
            )
        return response

    async def resume_approval(
        self,
        decisions: List[Dict[str, Any]],
        *,
        source: Optional[Dict[str, Any]] = None,
        anchor: Optional[int] = None,
    ) -> str:
        """Continue a turn paused for approval with the human's ``decisions``.

        Returns the reply text, or ``""`` when the turn paused again
        (``pending_interrupt`` is then set).
        """
        if not self._chat_started:
            raise ValueError("Chat not initialized - call start_chat() first")
        await self._drain_writer()
        await self._set_current_source(source)
        self.pending_interrupt = None
        if self._is_mcp_source():
            await self._taint_self_evidence()
        self._turn_speaker = await self._chat_speaker()
        system_context = await self.context_assembler.assemble(
            self._context_user_id(),
            self._turn_query,
            extra_system_context=self._turn_extra_context,
            thread_id=self._thread_id,
            runtime={**self._runtime_facts(), "speaker": self._turn_speaker},
            **self._plan_context_kwargs(),
        )
        self._turn_system_context = system_context
        self._turn_resumed = True
        executed_tool_calls: list = []
        return await self._run_provider_turn(
            "chat",
            lambda: self.provider.resume_message(
                decisions,
                events=self.events,
                executed_tool_calls=executed_tool_calls,
                thread_id=self._thread_id,
                system_context=system_context,
                anchor=anchor,
            ),
        )

    async def abandon_approval(self, message: str) -> bool:
        """End a paused turn without running its actions (see ``abandon_pending``)."""
        self.pending_interrupt = None
        self._current_file_id = None
        self._current_source = None
        self._current_source_trusted = None
        return await self.provider.abandon_pending(self._thread_id, message)

    # -- background graph compilation -----------------------------------------

    def _schedule_compile(self, response: Any, mode: str) -> None:
        if not is_postgres_configured():
            return
        task = asyncio.create_task(self._maybe_enqueue_compile(response, mode))
        self._background_tasks.add(task)  # keep a reference until it finishes
        task.add_done_callback(self._background_tasks.discard)

    def _turn_kind(self, mode: str) -> str:
        """Short tag of the turn for the grounding row."""
        config = getattr(self.provider, "config", None)
        if mode == "research":
            return "research"
        if self._autonomous or getattr(config, "unattended", False):
            return "unattended"
        if not self._self_writes_allowed():
            return "restricted"
        return "live"

    def _schedule_grounding(self, response: Any, text: str, mode: str) -> None:
        """Write the turn's grounding row in the background. Never raises into the turn."""
        try:
            if not is_postgres_configured():
                return
            user_id = self._context_user_id()
            control = CURRENT_TURN.get()
            if not user_id or not self._thread_id or (control is not None and control.leaves_no_trace):
                return
            thread_id = self._thread_id
            provider = self.provider
            turn_messages = list(getattr(response, "new_messages", None) or [])
            user_text = self._turn_text
            prompt_text = self._turn_system_context
            kind = self._turn_kind(mode)
            partial = bool(self._turn_resumed)  # only the messages after the resume are in the response
            chat_id = self._chat_id or thread_id
            store = self._get_self_store()

            async def load_history() -> List[Any]:
                return await provider.get_thread_messages(thread_id)

            async def write() -> None:
                from .grounding import record_turn

                await record_turn(
                    store,
                    user_id=user_id,
                    chat_id=chat_id,
                    turn_kind=kind,
                    final_text=text,
                    turn_messages=turn_messages,
                    user_text=user_text,
                    prompt_text=prompt_text,
                    load_history=load_history,
                    thread_id=thread_id,
                    partial=partial,
                )

            task = asyncio.create_task(write())
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
        except Exception:
            logger.warning("Could not schedule the grounding record", exc_info=True)

    async def _maybe_enqueue_compile(self, response: Any, mode: str) -> None:
        """Enqueue a graph compile for research turns, compaction or every N turns.

        A turn that is not due leaves an idle marker instead, so the worker
        compiles the chat once it has been quiet for a while (short chats, and
        the tail of long ones, would otherwise never reach the graph).
        """
        try:
            every = self._compile_every_turns()
            turns = await self._count_turn() if every > 0 else 0
            due = (
                mode == "research"
                or bool(getattr(response, "compacted", False))
                or (every > 0 and turns >= every)
            )
            # Ids were captured by the provider around the invoke. On compaction the
            # dropped messages only exist in the checkpoint from before the turn.
            checkpoint_id = (
                getattr(response, "checkpoint_id_before", None)
                if getattr(response, "compacted", False) and mode != "research"
                else None
            ) or getattr(response, "checkpoint_id", None)
            if not checkpoint_id:
                logger.warning(
                    "No checkpoint for thread %s; skipping graph compile",
                    self._thread_id,
                )
                return
            if not due:
                await self._mark_idle(checkpoint_id, mode)
                return
            from commands import enqueue as enqueue_module

            enqueued = await enqueue_module.enqueue_graph_compile(
                self._thread_id, checkpoint_id, mode, self._context_user_id()
            )
            if enqueued:
                await self._reset_turn_count()
                await self._clear_idle()
            else:
                await self._mark_idle(checkpoint_id, mode)
        except Exception as e:
            logger.warning("Graph compile trigger failed: %s", e, exc_info=True)

    async def _mark_idle(self, checkpoint_id: str, mode: str) -> None:
        """Leave a marker so the worker compiles this chat when it goes idle."""
        from commands import idle_compile

        # Autonomous task threads have no user to remember; they keep the plain
        # every-N-turns trigger.
        if idle_compile.idle_seconds() <= 0 or not self._context_user_id():
            return
        try:
            await asyncio.to_thread(
                idle_compile.mark_active,
                self._get_redis(),
                self._thread_id,
                self._context_user_id(),
                checkpoint_id,
                mode,
            )
        except Exception as e:
            logger.warning(
                "Could not record idle-compile marker for thread %s: %s",
                self._thread_id,
                e,
            )

    async def _clear_idle(self) -> None:
        from commands import idle_compile

        try:
            await asyncio.to_thread(
                idle_compile.clear, self._get_redis(), self._thread_id
            )
        except Exception as e:
            logger.debug("Could not clear idle-compile marker: %s", e)

    @staticmethod
    def _compile_every_turns() -> int:
        raw = (os.getenv("SPARKY_COMPILE_EVERY_TURNS") or "").strip()
        try:
            return max(0, int(raw)) if raw else DEFAULT_COMPILE_EVERY_TURNS
        except ValueError:
            return DEFAULT_COMPILE_EVERY_TURNS

    def _turn_counter_key(self) -> str:
        return f"sparky:compile:turns:{self._thread_id}"

    def _get_redis(self) -> Any:
        if self._redis_client is None:
            from commands.bus_config import get_redis_client

            self._redis_client = get_redis_client()
        return self._redis_client

    async def _count_turn(self) -> int:
        """Increment and return the turns since the last enqueue (Redis, else local)."""
        key = self._turn_counter_key()
        try:
            return await asyncio.to_thread(self._incr_counter, key)
        except Exception as e:
            logger.debug("Redis turn counter unavailable (%s); using local counter", e)
            self._local_turns[key] = self._local_turns.get(key, 0) + 1
            return self._local_turns[key]

    def _incr_counter(self, key: str) -> int:
        client = self._get_redis()
        count = int(client.incr(key))
        client.expire(key, COMPILE_COUNTER_TTL_SECONDS)  # abandoned threads expire
        return count

    async def _reset_turn_count(self) -> None:
        key = self._turn_counter_key()
        self._local_turns.pop(key, None)
        try:
            await asyncio.to_thread(self._get_redis().delete, key)
        except Exception as e:
            logger.debug("Could not reset Redis turn counter: %s", e)

    async def generate(self, prompt: str) -> str:
        """Generate a one-off response without chat history."""
        return await self.provider.generate_content(prompt)


def main():
    """Example usage of the AgentOrchestrator class."""
    try:
        # Create provider
        # Import here to avoid circular dependencies and keep example self-contained
        from services import create_services
        from sparky.chat_models import default_agent_model
        from sparky.providers import LangChainProvider, ProviderConfig

        config = ProviderConfig(model_name=default_agent_model())
        provider = LangChainProvider(config)

        # Create services (required for dependency injection)
        # Use already imported get_database_manager, KnowledgeRepository, Events
        db_manager = get_database_manager()
        db_manager.connect()
        repository = KnowledgeRepository(db_manager)

        events = Events()
        services = create_services(
            repository=repository,
            events=events,
            provider=provider,
        )

        orchestrator = AgentOrchestrator(
            provider=provider,
            message_service=services["message_service"],
            user_service=services["user_service"],
            file_service=services["file_service"],
            chat_service=services["chat_service"],
            token_service=services["token_service"],
        )
        logger.info("Sparky initialized! Type 'quit' to exit.\n")
        run_async(orchestrator.start_chat())

        while True:
            user_input = input("You: ").strip()
            if user_input.lower() in ["quit", "exit", "q"]:
                logger.info("Goodbye!")
                break
            if not user_input:
                continue

            try:
                response = run_async(
                    orchestrator.send_message(user_input, "default_task_id")
                )
                logger.info("Bot: %s\n", response)
            except KeyboardInterrupt:
                logger.info(
                    "\nOperation cancelled by user. You can enter a new prompt."
                )
                continue

    except ValueError as e:
        logger.error("Error: %s", e)
        logger.info("\nPlease create a .env file with your API key")
    except Exception as e:
        logger.error("An error occurred: %s", e)


if __name__ == "__main__":
    main()
