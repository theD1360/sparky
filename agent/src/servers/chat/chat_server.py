import asyncio
import json
import os
import signal
import traceback
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from logging import getLogger
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import aiofiles
from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from middleware.auth_middleware import get_current_user
from pydantic import BaseModel

# Import the necessary components for the agent orchestrator
from database.database import get_database_manager
from database.repository import KnowledgeRepository
from events.resource_events import emit_resource_event
from models import (
    ChatMessagePayload,
    ChatReadyPayload,
    ConnectPayload,
    ErrorPayload,
    MessageType,
    ReadyPayload,
    StartChatPayload,
    StatusPayload,
    SwitchChatPayload,
    ThoughtPayload,
    TokenUsagePayload,
    ToolLoadingProgressPayload,
    ToolResultPayload,
    ToolUsePayload,
    WSMessage,
)

# Import routers
from servers.chat.routes import (
    admin_router,
    auth_router,
    chats_router,
    health_router,
    models_router,
    prompts_router,
    resources_router,
    user_management_router,
    user_router,
)
from sparky import AgentOrchestrator
from sparky.constants import SPARKY_CHAT_PID_FILE
from sparky.langchain_toolchain import LangChainToolchain
from sparky.logging_config import setup_logging
from sparky.middleware import (
    CommandPromptMiddleware,
    FileAttachmentMiddleware,
    ResourceFetchingMiddleware,
    SelfModificationGuard,
)
from sparky.providers import LangChainProvider, ProviderConfig


class ToolUsageData(BaseModel):
    user_id: str
    chat_id: Optional[str] = None
    tool_name: str
    tool_args: dict
    result: Optional[str] = None


# --- Application Setup ---
load_dotenv()
setup_logging()

# Shared resources loaded once at server startup
_startup_error: str | None = None
_connection_manager: "ConnectionManager | None" = None
_task_events_subscriber_task = None
_resource_events_subscriber_task = None

logger = getLogger(__name__)


class ConnectionManager:
    """Manages agent orchestrator instances and websocket connections per user."""

    def __init__(self, session_timeout_minutes: int = 60):
        """Initialize the connection manager.

        Args:
            session_timeout_minutes: Timeout for inactive connections in minutes
        """
        # user_id -> chat_id -> agent orchestrator instance
        self.bot_sessions: Dict[str, Dict[str, AgentOrchestrator]] = {}
        # user_id -> chat_id -> repository used by that chat's services
        self.repositories: Dict[str, Dict[str, KnowledgeRepository]] = {}
        # user_id -> current active chat_id
        self.current_chat: Dict[str, str] = {}
        # user_id -> last activity timestamp
        self.last_activity: Dict[str, datetime] = {}
        # user_id -> every websocket the user currently has open (oldest first). A user
        # can have several tabs; none of them is "the" connection.
        self.active_connections: Dict[str, List[WebSocket]] = {}
        # id(websocket) -> chat_id that socket currently has open (set on a successful
        # start_chat/switch_chat, cleared on disconnect or when it switches away).
        self.socket_chats: Dict[int, str] = {}  # keyed by id(websocket)
        # user_id -> role names, recorded at connect time (no DB query per resource event);
        # cleared when the user's last socket goes away.
        self.user_roles: Dict[str, Set[str]] = {}
        # id(websocket) of sockets that connected with a verified token; only these
        # receive resource_event frames.
        self.authenticated_sockets: Set[int] = set()
        # user_id -> LangChainToolchain instance (one per websocket connection)
        self.langchain_toolchains: Dict[str, LangChainToolchain] = {}
        # user_id -> background MCP discovery task
        self._mcp_load_tasks: Dict[str, asyncio.Task] = {}
        # user_id -> tools initialized flag
        self.tools_initialized: Dict[str, bool] = {}
        # (user_id, chat_id) -> lock so start_chat and switch_chat cannot race
        self._chat_init_locks: Dict[Tuple[str, str], asyncio.Lock] = {}
        self.session_timeout = timedelta(minutes=session_timeout_minutes)

    def _chat_init_lock(self, user_id: str, chat_id: str) -> asyncio.Lock:
        """Per-chat lock for create/start/switch so memory is ready before chat_ready."""
        key = (user_id, chat_id)
        lock = self._chat_init_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._chat_init_locks[key] = lock
        return lock

    @staticmethod
    def _bot_chat_ready(bot: AgentOrchestrator) -> bool:
        """True once start_chat finished (safe to accept user messages)."""
        return bool(getattr(bot, "chat_ready", False))

    async def initialize_tools_for_user(
        self, user_id: str, websocket: WebSocket
    ) -> Tuple[Optional[LangChainToolchain], Optional[str]]:
        """Initialize tools for a user and send progress updates via WebSocket.

        Creates a new LangChainToolchain instance per websocket connection for stateful sessions.

        Args:
            user_id: User identifier
            websocket: WebSocket connection for sending progress updates

        Returns:
            Tuple of (toolchain, error_message)
        """
        if (
            self.tools_initialized.get(user_id, False)
            and user_id in self.langchain_toolchains
        ):
            existing = self.langchain_toolchains[user_id]
            cached = getattr(existing, "_cached_tools", None)
            load_task = self._mcp_load_tasks.get(user_id)
            load_in_flight = load_task is not None and not load_task.done()
            # Reload when a prior discovery was cancelled/failed before caching tools.
            if not load_in_flight and (cached is None or len(cached) == 0):
                logger.warning(
                    f"[{user_id}] Existing toolchain has no usable tools "
                    f"(cached={None if cached is None else len(cached)}); "
                    "clearing and reloading MCP servers"
                )
                self.tools_initialized.pop(user_id, None)
                self.langchain_toolchains.pop(user_id, None)
            else:
                logger.info(
                    f"[{user_id}] Tools already initialized for user, reusing existing toolchain"
                )
                return existing, None

        logger.info(f"[{user_id}] Initializing tools for websocket connection...")

        # Define progress callback to send updates to client
        async def progress_callback(server_name: str, status: str, message: str):
            """Send tool loading progress to the user's open sockets.

            Tool discovery is per user (one shared toolchain), not per chat or tab, so the
            update goes to every socket the user still has open.
            """
            if not self.active_connections.get(user_id):
                return
            await self.send_to_user(
                user_id,
                WSMessage(
                    type=MessageType.tool_loading_progress,
                    data=ToolLoadingProgressPayload(
                        tool_name=server_name,
                        status=status,
                        message=message,
                    ),
                ).to_text(),
            )
            # Small delay for visual feedback
            if status == "loading":
                await asyncio.sleep(0.05)

        try:
            # Create new LangChainToolchain for this websocket connection
            from sparky.initialization import create_langchain_toolchain

            extra_servers = await self._get_user_mcp_extras(user_id)
            toolchain, error = await create_langchain_toolchain(
                log_prefix=f"[{user_id}]",
                extra_servers=extra_servers,
            )

            if error:
                logger.error(f"[{user_id}] Failed to create toolchain: {error}")
                return None, error

            if toolchain:
                # Store toolchain for this user immediately so the socket can become
                # ready without waiting on slow stdio MCP cold-starts (polywatch hang lesson).
                self.langchain_toolchains[user_id] = toolchain
                self.tools_initialized[user_id] = True

                # Cancel any previous in-flight discovery for this user.
                existing = self._mcp_load_tasks.pop(user_id, None)
                if existing and not existing.done():
                    existing.cancel()

                async def _load_tools_background() -> None:
                    try:
                        tools = await toolchain.get_langchain_tools(
                            on_progress=progress_callback
                        )
                        logger.info(
                            f"[{user_id}] Tools initialized successfully: "
                            f"{len(tools)} tool(s) from "
                            f"{len(toolchain.client.connections)} server(s)"
                        )
                        await progress_callback(
                            "all",
                            "loaded",
                            f"Loaded {len(tools)} tool(s)",
                        )
                    except asyncio.CancelledError:
                        logger.info(f"[{user_id}] Background MCP tool load cancelled")
                        raise
                    except Exception as load_exc:
                        logger.error(
                            f"[{user_id}] Background MCP tool load failed: {load_exc}"
                        )
                        await progress_callback(
                            "all",
                            "error",
                            f"Tool load failed: {load_exc}",
                        )
                    finally:
                        if self._mcp_load_tasks.get(user_id) is asyncio.current_task():
                            self._mcp_load_tasks.pop(user_id, None)

                task = asyncio.create_task(
                    _load_tools_background(),
                    name=f"mcp-load-{user_id}",
                )
                self._mcp_load_tasks[user_id] = task
                logger.info(
                    f"[{user_id}] MCP tool discovery started in background "
                    f"({len(toolchain.client.connections)} server(s)); "
                    "WebSocket ready will not wait for completion"
                )
                return toolchain, None
            else:
                error_msg = "Toolchain created but is None"
                logger.error(f"[{user_id}] {error_msg}")
                return None, error_msg

        except Exception as e:
            error_msg = f"Error initializing tools: {e}"
            logger.error(f"[{user_id}] {error_msg}")
            logger.error(f"[{user_id}] Traceback: {traceback.format_exc()}")
            return None, error_msg

    async def _get_user_mcp_extras(self, user_id: str) -> Dict[str, Any]:
        """Load per-user remote MCP extras from user preferences."""
        try:
            db_url = os.getenv("SPARKY_DB_URL")
            if not db_url:
                return {}
            db_manager = get_database_manager(db_url=db_url)
            if not db_manager.engine:
                await db_manager.connect()
            from services.user_service import UserService

            user_service = UserService(KnowledgeRepository(db_manager))
            extras = await user_service.get_user_preference(user_id, "mcp.extra", [])
            if not isinstance(extras, list):
                return {}
            out: Dict[str, Any] = {}
            for entry in extras:
                if not isinstance(entry, dict):
                    continue
                name = (entry.get("name") or "").strip()
                if not name:
                    continue
                out[name] = {k: v for k, v in entry.items() if k != "name"}
            return out
        except Exception as e:
            logger.warning(f"[{user_id}] Failed to load user MCP extras: {e}")
            return {}

    async def reload_tools_for_user(self, user_id: str) -> Tuple[int, Optional[str]]:
        """Recreate this user's toolchain (system + extras) and refresh active bots.

        Returns:
            Tuple of (tool_count_estimate_or_server_count, error_message)
        """
        from sparky.initialization import create_langchain_toolchain
        from sparky.mcp_toolkit import clear_mcp_tool_cache

        clear_mcp_tool_cache()
        existing_task = self._mcp_load_tasks.pop(user_id, None)
        if existing_task and not existing_task.done():
            existing_task.cancel()

        self.tools_initialized.pop(user_id, None)
        self.langchain_toolchains.pop(user_id, None)

        extra_servers = await self._get_user_mcp_extras(user_id)
        toolchain, error = await create_langchain_toolchain(
            log_prefix=f"[{user_id}:reload]",
            extra_servers=extra_servers,
        )
        if error or not toolchain:
            return 0, error or "Failed to create toolchain"

        self.langchain_toolchains[user_id] = toolchain
        self.tools_initialized[user_id] = True

        # Warm tools and rebind active bots for this user
        try:
            tools = await toolchain.get_langchain_tools()
        except Exception as e:
            logger.warning(f"[{user_id}] Tool warm after reload failed: {e}")
            tools = []

        bots = self.bot_sessions.get(user_id, {})
        for chat_id, bot in list(bots.items()):
            try:
                # Rebuilds the agent with the bot's checkpointer and sub-agents.
                bot.reload_tools(toolchain, tools)
            except Exception as e:
                logger.warning(
                    f"[{user_id}:{chat_id}] Failed to rebind tools after reload: {e}"
                )

        return len(tools), None

    async def set_chat_model(self, user_id: str, chat_id: str, model_name: str) -> str:
        """Persist chat model and live-swap if a bot session exists."""
        bot = None
        if user_id in self.bot_sessions:
            bot = self.bot_sessions[user_id].get(chat_id)
        if bot is not None:
            await bot.set_model(model_name)
            return model_name
        return model_name

    async def _maybe_start_agent_loop(self, toolchain: LangChainToolchain):
        """Deprecated: background tasks run in the command-bus worker process.

        Kept as a no-op for call-site compatibility.
        """
        logger.debug(
            "In-process agent loop is retired; start `sparky agent worker` instead"
        )
        return

    async def _start_chat_or_discard(
        self, bot: AgentOrchestrator, user_id: str, chat_id: str, **kwargs
    ) -> None:
        """Run ``bot.start_chat``; if it fails, unregister and close the bot."""
        try:
            await bot.start_chat(user_id=user_id, chat_id=chat_id, **kwargs)
        except BaseException as exc:
            sessions = self.bot_sessions.get(user_id)
            if sessions and sessions.get(chat_id) is bot:
                del sessions[chat_id]
            if self.repositories.get(user_id):
                self.repositories[user_id].pop(chat_id, None)
            if isinstance(exc, PermissionError):
                logger.warning(
                    f"[{user_id}:{chat_id}] start_chat refused, dropping bot: {exc}"
                )
            try:
                await bot.aclose()
            except Exception:
                logger.warning(
                    f"[{user_id}:{chat_id}] Failed to close bot after failed start_chat",
                    exc_info=True,
                )
            raise

    async def create_bot_for_chat(
        self,
        user_id: str,
        chat_id: str,
        chat_name: Optional[str] = None,
    ) -> AgentOrchestrator:
        """Create or retrieve agent orchestrator for a specific chat.

        Args:
            user_id: User identifier
            chat_id: Chat identifier
            chat_name: Optional display name for the chat

        Returns:
            AgentOrchestrator instance for the chat
        """
        async with self._chat_init_lock(user_id, chat_id):
            return await self._create_bot_for_chat_unlocked(
                user_id, chat_id, chat_name=chat_name
            )

    async def _create_bot_for_chat_unlocked(
        self,
        user_id: str,
        chat_id: str,
        chat_name: Optional[str] = None,
        must_exist: bool = False,
    ) -> AgentOrchestrator:
        """Create/retrieve bot; caller must hold `_chat_init_lock` for this chat.

        With ``must_exist`` a chat that is not in the database (e.g. deleted) is refused
        with ``PermissionError`` instead of being created.
        """
        # Check if bot already exists for this chat
        if user_id in self.bot_sessions and chat_id in self.bot_sessions[user_id]:
            bot = self.bot_sessions[user_id][chat_id]
            if not self._bot_chat_ready(bot):
                logger.info(
                    f"[{user_id}:{chat_id}] Existing bot not ready, finishing start_chat"
                )
                await self._start_chat_or_discard(
                    bot,
                    user_id,
                    chat_id,
                    chat_name=chat_name or f"Chat {chat_id[:8]}",
                )
            else:
                logger.info(f"[{user_id}:{chat_id}] Reusing existing bot instance")
            return bot

        # Create new bot instance for this chat
        logger.info(f"[{user_id}:{chat_id}] Creating new bot instance")

        # Ensure user exists in our data structures
        if user_id not in self.bot_sessions:
            self.bot_sessions[user_id] = {}
            self.repositories[user_id] = {}

        # Repository for this chat's services
        db_url = os.getenv("SPARKY_DB_URL")
        if not db_url:
            raise ValueError(
                f"[{user_id}:{chat_id}] SPARKY_DB_URL not set; cannot create chat services"
            )
        db_manager = get_database_manager(db_url=db_url)
        await db_manager.connect()
        repository = KnowledgeRepository(db_manager)
        if must_exist and not await repository.get_chat(chat_id):
            raise PermissionError(f"chat {chat_id} does not exist")
        self.repositories.setdefault(user_id, {})[chat_id] = repository

        # Create bot with user-specific callbacks
        logger.info(f"[{user_id}:{chat_id}] Creating bot instance with callbacks")

        async def send_to_chat(text: str) -> None:
            # Only the sockets that have this chat open; never raises.
            await self.send_to_chat(user_id, chat_id, text)

        async def send_tool_use_notification(tool_name, tool_args):
            if self.sockets_for_chat(user_id, chat_id):
                try:
                    # Ensure args are JSON-serializable (best effort)
                    def _to_plain(x):
                        if isinstance(x, (str, int, float, bool)) or x is None:
                            return x
                        if isinstance(x, dict) or hasattr(x, "items"):
                            try:
                                items = x.items() if hasattr(x, "items") else x
                                return {str(k): _to_plain(v) for k, v in items}
                            except Exception:
                                return {
                                    str(k): _to_plain(v) for k, v in dict(x).items()
                                }
                        if isinstance(x, (list, tuple, set)) or (
                            hasattr(x, "__iter__")
                            and not isinstance(x, (str, bytes, bytearray))
                        ):
                            try:
                                return [_to_plain(v) for v in list(x)]
                            except Exception:
                                return [_to_plain(v) for v in x]
                        try:
                            return json.loads(json.dumps(x))
                        except Exception:
                            return str(x)

                    payload = ToolUsePayload(
                        name=str(tool_name), args=_to_plain(tool_args)
                    )
                    msg = WSMessage(
                        type=MessageType.tool_use,
                        data=payload,
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(msg.to_text())
                except Exception:
                    # Fallback to a simple status message if anything goes wrong
                    fallback = WSMessage(
                        type=MessageType.status,
                        data=StatusPayload(message=f"Using tool {tool_name}"),
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(fallback.to_text())

        async def send_tool_result_notification(tool_name, result_text, status=None):
            if self.sockets_for_chat(user_id, chat_id):
                try:
                    # Ensure result is a string
                    if not isinstance(result_text, str):
                        result_text = "" if result_text is None else str(result_text)

                    # Parse structured data from result
                    result_content = None
                    messages = None
                    try:
                        # Try to parse as JSON to extract structured data
                        parsed_result = json.loads(result_text) if result_text else None
                        if isinstance(parsed_result, dict):
                            result_content = (
                                parsed_result.get("result")
                                or parsed_result.get("content")
                                or parsed_result
                            )
                            messages = parsed_result.get(
                                "messages"
                            ) or parsed_result.get("message")
                            if messages and not isinstance(messages, list):
                                messages = [messages]
                    except (json.JSONDecodeError, TypeError):
                        # Not JSON, use as-is
                        pass

                    payload = ToolResultPayload(
                        name=str(tool_name),
                        result=result_text,
                        status=status,
                        result_content=result_content,
                        messages=messages,
                    )
                    msg = WSMessage(
                        type=MessageType.tool_result,
                        data=payload,
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(msg.to_text())
                except Exception:
                    # Fallback to status message
                    fallback = WSMessage(
                        type=MessageType.status,
                        data=StatusPayload(message=f"Tool {tool_name} finished."),
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(fallback.to_text())

        async def send_thought_notification(thought_text):
            if self.sockets_for_chat(user_id, chat_id):
                try:
                    # Ensure thought is a string
                    if not isinstance(thought_text, str):
                        thought_text = "" if thought_text is None else str(thought_text)
                    payload = ThoughtPayload(text=thought_text)
                    msg = WSMessage(
                        type=MessageType.thought,
                        data=payload,
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(msg.to_text())
                except Exception:
                    # Fallback to status message
                    fallback = WSMessage(
                        type=MessageType.status,
                        data=StatusPayload(message="Thinking..."),
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(fallback.to_text())

        async def send_token_usage_notification(usage_dict):
            if self.sockets_for_chat(user_id, chat_id):
                try:
                    # Validate and extract token counts from the usage dict
                    input_tokens = usage_dict.get("input_tokens", 0)
                    output_tokens = usage_dict.get("output_tokens", 0)
                    total_tokens = usage_dict.get(
                        "total_tokens", input_tokens + output_tokens
                    )
                    cached_tokens = usage_dict.get("cached_tokens")

                    payload = TokenUsagePayload(
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        total_tokens=total_tokens,
                        cached_tokens=cached_tokens,
                    )
                    msg = WSMessage(
                        type=MessageType.token_usage,
                        data=payload,
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(msg.to_text())
                except Exception as e:
                    logger.warning(f"Failed to send token usage: {e}")

        async def send_token_estimate_notification(estimated_tokens, source):
            if self.sockets_for_chat(user_id, chat_id):
                try:
                    from models import TokenEstimatePayload

                    payload = TokenEstimatePayload(
                        estimated_tokens=estimated_tokens,
                        source=source,
                    )
                    msg = WSMessage(
                        type=MessageType.token_estimate,
                        data=payload,
                        user_id=user_id,
                        chat_id=chat_id,
                    )
                    await send_to_chat(msg.to_text())
                except Exception as e:
                    logger.warning(f"Failed to send token estimate: {e}")

        # Create LLM provider (per-chat model → AGENT_MODEL → default)
        from services.model_catalog import resolve_chat_model

        chat_model_override = None
        if repository:
            try:
                chat_node = await repository.get_chat(chat_id)
                if chat_node and chat_node.properties:
                    chat_model_override = chat_node.properties.get("model")
            except Exception as e:
                logger.warning(
                    f"[{user_id}:{chat_id}] Could not load chat model preference: {e}"
                )
        model_name = resolve_chat_model(chat_model_override)
        config = ProviderConfig(model_name=model_name)
        provider = LangChainProvider(config)
        logger.info(f"[{user_id}:{chat_id}] Using model: {model_name}")

        # Create services for dependency injection (required)
        from services import create_services
        from utils.events import Events

        # Create events first (bot will create its own, but we need one for token service)
        events = Events()

        services = create_services(
            repository=repository,
            events=events,
            provider=provider,
        )
        logger.debug(f"[{user_id}:{chat_id}] Created services via dependency injection")

        # Get langchain_toolchain for this user
        langchain_toolchain = self.langchain_toolchains.get(user_id)
        if not langchain_toolchain:
            raise ValueError(
                f"LangChainToolchain not initialized for user {user_id}. "
                "Call initialize_tools_for_user() first."
            )

        bot = AgentOrchestrator(
            provider=provider,
            message_service=services["message_service"],
            user_service=services["user_service"],
            file_service=services["file_service"],
            chat_service=services["chat_service"],
            token_service=services["token_service"],
            middlewares=[
                SelfModificationGuard(),
                FileAttachmentMiddleware(),
                ResourceFetchingMiddleware(),
                CommandPromptMiddleware(),
            ],
            langchain_toolchain=langchain_toolchain,
        )

        # Subscribe to all bot events using consistent event subscription pattern
        from events import BotEvents

        # WebSocket notifications
        bot.events.subscribe(BotEvents.TOOL_USE, send_tool_use_notification)
        bot.events.subscribe(BotEvents.TOOL_RESULT, send_tool_result_notification)
        bot.events.subscribe(BotEvents.THOUGHT, send_thought_notification)
        bot.events.subscribe(BotEvents.TOKEN_USAGE, send_token_usage_notification)
        bot.events.subscribe(BotEvents.TOKEN_ESTIMATE, send_token_estimate_notification)

        # Note: Message persistence is handled automatically by AgentOrchestrator's
        # internal event handlers (_register_event_handlers), so no additional
        # subscriptions are needed here to avoid duplicate saves.

        # Store bot instance for this chat
        self.bot_sessions[user_id][chat_id] = bot

        # Start the chat for this bot
        await self._start_chat_or_discard(
            bot,
            user_id,
            chat_id,
            chat_name=chat_name or f"Chat {chat_id[:8]}",
        )

        # Update current chat tracking
        self.current_chat[user_id] = chat_id

        logger.info(f"[{user_id}:{chat_id}] Bot instance created and chat started")
        return bot

    async def switch_chat(self, user_id: str, chat_id: str) -> AgentOrchestrator:
        """Switch to a different chat for a user.

        Args:
            user_id: User identifier
            chat_id: Chat identifier to switch to

        Returns:
            AgentOrchestrator instance for the chat
        """
        logger.info(f"[{user_id}] Switching to chat {chat_id}")

        # Serialize with create/start so we never emit chat_ready before memory exists.
        async with self._chat_init_lock(user_id, chat_id):
            # Update current chat tracking; restored if the switch is refused
            had_previous = user_id in self.current_chat
            previous_chat = self.current_chat.get(user_id)
            self.current_chat[user_id] = chat_id
            self.last_activity[user_id] = datetime.utcnow()

            try:
                # Get or create bot for this chat
                if (
                    user_id in self.bot_sessions
                    and chat_id in self.bot_sessions[user_id]
                ):
                    bot = self.bot_sessions[user_id][chat_id]
                    # `_chat_id` is set at the start of start_chat; memory is the real ready signal.
                    if not self._bot_chat_ready(bot):
                        logger.info(
                            f"[{user_id}:{chat_id}] Bot exists but memory not set, initializing..."
                        )
                        await self._start_chat_or_discard(
                            bot,
                            user_id,
                            chat_id,
                            chat_name=None,  # Will use existing chat name
                        )
                    logger.info(f"[{user_id}:{chat_id}] Reusing existing bot for chat")
                    return bot

                # Create new bot for this chat (already holding the lock)
                logger.info(f"[{user_id}:{chat_id}] Creating new bot for chat")
                return await self._create_bot_for_chat_unlocked(
                    user_id, chat_id, must_exist=True
                )
            except BaseException:
                if self.current_chat.get(user_id) == chat_id:
                    if had_previous:
                        self.current_chat[user_id] = previous_chat
                    else:
                        self.current_chat.pop(user_id, None)
                raise

    def connect(
        self,
        user_id: str,
        websocket: WebSocket,
        roles: Optional[Iterable[str]] = None,
        authenticated: bool = False,
    ):
        """Register a websocket for a user (a user may have several at once).

        Args:
            user_id: User identifier
            websocket: WebSocket connection
            roles: The authenticated user's role names (used to route admin-scope
                resource events); None means unknown and never overwrites a cached
                set. Only an ``authenticated`` connect may set roles.
            authenticated: True when the socket connected with a verified token.
        """
        if authenticated:
            self.authenticated_sockets.add(id(websocket))
            if roles is not None:
                self.user_roles[user_id] = set(roles)
        self.user_roles.setdefault(user_id, set())
        sockets = self.active_connections.setdefault(user_id, [])
        if websocket not in sockets:
            sockets.append(websocket)
        self.last_activity[user_id] = datetime.utcnow()
        logger.info(f"[{user_id}] WebSocket connected ({len(sockets)} open)")

    def disconnect(self, user_id: str, websocket: WebSocket) -> bool:
        """Unregister one websocket, leaving the user's other sockets and all bots alone.

        Idempotent. Returns True when that was the user's last socket.
        """
        # Do not cancel MCP discovery on disconnect — stdio cold-start is expensive and
        # reconnects should reuse an in-flight or completed load. Only drop the socket.
        self.socket_chats.pop(id(websocket), None)
        self.authenticated_sockets.discard(id(websocket))
        sockets = self.active_connections.get(user_id)
        if sockets is not None and websocket in sockets:
            sockets.remove(websocket)
            self.last_activity[user_id] = datetime.utcnow()
            if not sockets:
                del self.active_connections[user_id]
                self.user_roles.pop(user_id, None)
                if user_id in self.langchain_toolchains:
                    logger.info(
                        f"[{user_id}] Last WebSocket disconnected "
                        "(toolchain preserved for reconnect)"
                    )
                logger.info(
                    f"[{user_id}] Last WebSocket disconnected (bot instances preserved)"
                )
                return True
            logger.info(
                f"[{user_id}] WebSocket disconnected ({len(sockets)} still open)"
            )
            return False
        return not self.active_connections.get(user_id)

    def is_connected(self, user_id: str) -> bool:
        """True while the user has at least one open socket."""
        return bool(self.active_connections.get(user_id))

    def bind_chat(
        self, user_id: str, websocket: WebSocket, chat_id: Optional[str]
    ) -> None:
        """Record which chat ``websocket`` has open (None clears it).

        Ignored for sockets that are not registered (already gone).
        """
        if websocket not in self.active_connections.get(user_id, ()):
            return
        if chat_id is None:
            self.socket_chats.pop(id(websocket), None)
        else:
            self.socket_chats[id(websocket)] = chat_id

    def sockets_for_chat(self, user_id: str, chat_id: Optional[str]) -> List[WebSocket]:
        """Sockets of ``user_id`` whose open chat is ``chat_id``."""
        if not chat_id:
            return []
        return [
            ws
            for ws in self.active_connections.get(user_id, ())
            if self.socket_chats.get(id(ws)) == chat_id
        ]

    def authenticated_sockets_for(self, user_id: str) -> List[WebSocket]:
        """Open sockets of ``user_id`` that connected with a verified token."""
        return [
            ws
            for ws in self.active_connections.get(user_id, ())
            if id(ws) in self.authenticated_sockets
        ]

    async def _send_or_drop(
        self,
        user_id: str,
        websocket: WebSocket,
        text: str,
        timeout: Optional[float] = None,
    ) -> bool:
        """Send to one socket; a failure (or timeout) unregisters it and never raises."""
        try:
            if timeout is None:
                await websocket.send_text(text)
            else:
                await asyncio.wait_for(websocket.send_text(text), timeout)
            return True
        except Exception as exc:
            logger.debug(f"[{user_id}] Dropping socket after failed send: {exc}")
            self.disconnect(user_id, websocket)
            return False

    async def send_to_sockets(
        self,
        user_id: str,
        sockets: List[WebSocket],
        text: str,
        timeout: Optional[float] = None,
        concurrent: bool = False,
    ) -> int:
        """Send ``text`` to each socket; returns how many received it. Never raises.

        With ``concurrent`` the sockets are written in parallel (one stalled socket
        cannot delay the others); ``timeout`` bounds each send.
        """
        if concurrent:
            results = await asyncio.gather(
                *(self._send_or_drop(user_id, ws, text, timeout) for ws in list(sockets))
            )
            return sum(1 for ok in results if ok)
        delivered = 0
        for ws in list(sockets):
            if await self._send_or_drop(user_id, ws, text, timeout):
                delivered += 1
        return delivered

    async def send_to_chat(self, user_id: str, chat_id: Optional[str], text: str) -> int:
        """Send a chat-scoped frame to every socket that has ``chat_id`` open."""
        return await self.send_to_sockets(
            user_id, self.sockets_for_chat(user_id, chat_id), text
        )

    async def send_to_user(self, user_id: str, text: str) -> int:
        """Send a user-scoped frame to all of the user's open sockets."""
        return await self.send_to_sockets(
            user_id, list(self.active_connections.get(user_id, ())), text
        )

    def get_active_connection_by_user(
        self, user_id: str, chat_id: Optional[str] = None
    ) -> Optional[Tuple[WebSocket, Optional[str]]]:
        """Get a WebSocket for a user (legacy helper; prefer ``sockets_for_chat``).

        Args:
            user_id: User identifier to lookup
            chat_id: When given, prefer a socket that has this chat open

        Returns:
            Tuple of (websocket, that socket's open chat id), or None if the user has no
            connection. Without a matching chat the most recent socket is returned.
        """
        sockets = self.active_connections.get(user_id)
        if not sockets:
            logger.debug(f"No active connection found for user {user_id}")
            return None
        matching = self.sockets_for_chat(user_id, chat_id)
        websocket = matching[-1] if matching else sockets[-1]
        return websocket, self.socket_chats.get(id(websocket))

    async def evict_chat(self, user_id: str, chat_id: str) -> None:
        """Forget a deleted chat: drop and close its bot and every per-chat binding."""
        bot = (self.bot_sessions.get(user_id) or {}).pop(chat_id, None)
        (self.repositories.get(user_id) or {}).pop(chat_id, None)
        self._chat_init_locks.pop((user_id, chat_id), None)
        if self.current_chat.get(user_id) == chat_id:
            self.current_chat.pop(user_id, None)
        for ws in self.sockets_for_chat(user_id, chat_id):
            self.socket_chats.pop(id(ws), None)
        if bot is not None:
            try:
                await bot.aclose()
            except Exception:
                logger.warning(
                    f"[{user_id}:{chat_id}] Failed to close bot of deleted chat",
                    exc_info=True,
                )

    def cleanup_expired_sessions(self) -> List[AgentOrchestrator]:
        """Remove bot sessions that have been inactive too long.

        Returns the dropped bots; the caller must ``aclose()`` them (see
        ``acleanup_expired_sessions``).
        """
        now = datetime.utcnow()
        expired = [
            sid
            for sid, last_active in self.last_activity.items()
            if now - last_active > self.session_timeout
        ]
        dropped_bots: List[AgentOrchestrator] = []
        for sid in expired:
            logger.info(f"[{sid}] Cleaning up expired session")
            dropped_bots.extend((self.bot_sessions.pop(sid, None) or {}).values())
            self.repositories.pop(sid, None)
            self.current_chat.pop(sid, None)
            self.tools_initialized.pop(sid, None)
            self.last_activity.pop(sid, None)
            for ws in self.active_connections.pop(sid, []):
                self.socket_chats.pop(id(ws), None)
            self.langchain_toolchains.pop(sid, None)
        return dropped_bots

    async def acleanup_expired_sessions(self) -> None:
        """Clean up expired sessions and stop the background tasks of their bots."""
        for bot in self.cleanup_expired_sessions():
            try:
                await bot.aclose()
            except Exception as e:
                logger.warning(f"Error closing bot of an expired session: {e}")

    def get_session_info(self) -> dict:
        """Get info about all sessions (for future admin endpoints).

        Returns:
            Dictionary with session information
        """
        return {
            "total_sessions": len(self.bot_sessions),
            "active_connections": len(self.active_connections),
            "sessions": {
                sid: {
                    "connected": sid in self.active_connections,
                    "connections": len(self.active_connections.get(sid, ())),
                    "last_activity": self.last_activity[sid].isoformat(),
                    "current_chat": self.current_chat.get(sid),
                    "total_chats": len(self.bot_sessions.get(sid, {})),
                    "tools_initialized": self.tools_initialized.get(sid, False),
                }
                for sid in self.bot_sessions.keys()
            },
        }


async def _periodic_cleanup():
    """Periodically clean up expired sessions."""
    global _connection_manager
    while True:
        await asyncio.sleep(300)  # Every 5 minutes
        if _connection_manager:
            logger.debug("Running periodic session cleanup")
            await _connection_manager.acleanup_expired_sessions()


def _create_pid_file():
    """Create the PID file for the server process."""
    try:
        with open(SPARKY_CHAT_PID_FILE, "w") as f:
            f.write(str(os.getpid()))
        logger.info(f"Created PID file: {SPARKY_CHAT_PID_FILE}")
    except Exception as e:
        logger.error(f"Failed to create PID file: {e}")


def _remove_pid_file():
    """Remove the PID file."""
    try:
        if os.path.exists(SPARKY_CHAT_PID_FILE):
            os.remove(SPARKY_CHAT_PID_FILE)
            logger.info(f"Removed PID file: {SPARKY_CHAT_PID_FILE}")
    except Exception as e:
        logger.error(f"Failed to remove PID file: {e}")


def _setup_signal_handlers():
    """Setup signal handlers for graceful shutdown."""

    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}, shutting down gracefully...")
        _remove_pid_file()
        os._exit(0)

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)


async def _load_user_roles(user) -> Optional[List[str]]:
    """Role names of an authenticated user; None (unknown) when unauthenticated or on
    any failure, so callers never overwrite a previously cached role set."""
    if user is None:
        return None
    try:
        from database.database import get_database_manager
        from services.user_management_service import UserManagementService

        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        async with db_manager.get_session() as db:
            return list(await UserManagementService(db).get_user_roles(user.id))
    except Exception as e:
        logger.warning("Could not load roles for user %s: %s", getattr(user, "id", "?"), e)
        return None


@asynccontextmanager
async def cleanup_server(app: FastAPI):
    """Cleanup the server process when the app is shut down."""
    cleanup_task = None
    events_task = None
    resource_events_task = None
    try:
        global _app_toolchain, _startup_error, _connection_manager
        global _task_events_subscriber_task, _resource_events_subscriber_task

        # Create PID file and setup signal handlers
        _create_pid_file()
        _setup_signal_handlers()

        # Initialize connection manager
        _connection_manager = ConnectionManager(session_timeout_minutes=60)
        logger.info("Connection manager initialized")

        # Durable LangGraph checkpoints (Postgres only); never block startup
        try:
            from sparky.checkpointing import is_postgres_configured, setup_checkpointer

            if is_postgres_configured():
                await setup_checkpointer(timeout=10)
        except Exception as e:
            logger.warning("LangGraph checkpoint setup failed: %s", e, exc_info=True)

        # Subscribe to worker task events for WebSocket fan-out
        from servers.chat.task_events_subscriber import run_task_events_subscriber

        events_task = asyncio.create_task(
            run_task_events_subscriber(_connection_manager)
        )
        _task_events_subscriber_task = events_task
        logger.info("Task events Redis subscriber started")

        # Resource-change signals (published by this server and the worker) -> WebSockets
        from servers.chat.resource_events_subscriber import (
            run_resource_events_subscriber,
        )

        resource_events_task = asyncio.create_task(
            run_resource_events_subscriber(_connection_manager)
        )
        _resource_events_subscriber_task = resource_events_task
        logger.info("Resource events Redis subscriber started")
        logger.info(
            "Background agent tasks run via `sparky agent worker` / compose service `worker`"
        )

        # Start periodic cleanup task
        cleanup_task = asyncio.create_task(_periodic_cleanup())
        logger.info("Periodic session cleanup task started")
        logger.info("Server ready")

        yield

        # Cleanup on shutdown
        try:
            from sparky.checkpointing import close_checkpointer

            await close_checkpointer()
        except Exception as e:
            logger.warning("Closing checkpointer failed: %s", e)

        if events_task:
            events_task.cancel()
            try:
                await events_task
            except asyncio.CancelledError:
                pass
            _task_events_subscriber_task = None

        if resource_events_task:
            resource_events_task.cancel()
            try:
                await resource_events_task
            except asyncio.CancelledError:
                pass
            _resource_events_subscriber_task = None

        if cleanup_task:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass

        # Cleanup langchain toolchains
        try:
            logger.info("Cleaning up LangChain toolchains...")
            if _connection_manager:
                for (
                    user_id,
                    toolchain,
                ) in _connection_manager.langchain_toolchains.items():
                    try:
                        await toolchain.cleanup()
                    except Exception as e:
                        logger.error(f"Error cleaning up toolchain for {user_id}: {e}")
        except Exception as e:
            logger.error(f"Error cleaning up toolchains: {e}")

        _remove_pid_file()

    except Exception as e:
        logger.error(f"Error cleaning up server: {e}")
        _remove_pid_file()


app = FastAPI(
    title="Sparky Chat Server",
    description="This server manages the bot's logic, history, and tool connections.",
    version="1.0.0",
    lifespan=cleanup_server,
)


def _cors_allow_origins() -> list[str]:
    """Browser origins allowed to call the API directly (no CRA proxy)."""
    raw = os.getenv("API_CORS_ORIGINS", "").strip()
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return [
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ]


_cors_origins = _cors_allow_origins()
_cors_credentials = not (len(_cors_origins) == 1 and _cors_origins[0] == "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(resources_router)
app.include_router(prompts_router)
app.include_router(models_router)
app.include_router(user_router)
app.include_router(chats_router)
app.include_router(admin_router)
app.include_router(user_management_router)


# File analysis function
async def _analyze_file(
    file_path: str, filename: str, content_type: str, file_size: int, content: bytes
) -> str:
    """Analyze file content using AI and return a description."""
    try:
        from sparky.chat_models import default_agent_model
        from sparky.providers import LangChainProvider, ProviderConfig

        # Use lightweight model for analysis
        config = ProviderConfig(model_name=default_agent_model())
        provider = LangChainProvider(config)
        provider.initialize_model()  # Initialize the model

        file_ext = filename.split(".")[-1].lower() if "." in filename else ""

        # Image analysis
        if content_type and content_type.startswith("image/"):
            try:
                import base64

                # Convert image to base64
                base64_image = base64.b64encode(content).decode("utf-8")

                prompt = """Analyze this image and provide a detailed but concise description. 
Include:
- What the image shows
- Key objects, people, or elements
- Colors, style, or notable features
- Any text visible in the image

Keep it under 100 words."""

                # Use Gemini's vision capabilities
                response = await provider.generate_content_with_image(
                    prompt, base64_image, content_type
                )
                return response.strip()
            except Exception as e:
                logger.error(f"Error analyzing image: {e}")
                return f"Image file ({content_type})"

        # Text/code file analysis
        text_extensions = {
            "txt",
            "md",
            "json",
            "xml",
            "html",
            "css",
            "js",
            "ts",
            "py",
            "java",
            "c",
            "cpp",
            "h",
            "hpp",
            "go",
            "rs",
            "rb",
            "php",
            "yaml",
            "yml",
            "toml",
            "ini",
            "cfg",
            "conf",
            "sh",
            "bash",
            "sql",
            "csv",
        }

        if file_ext in text_extensions and file_size < 100000:  # Under 100KB
            try:
                text_content = content.decode("utf-8")

                prompt = f"""Analyze this {file_ext} file and provide a brief summary (under 50 words).
What does it contain? What is its purpose?

File: {filename}
Content preview (first 500 chars):
{text_content[:500]}"""

                response = await provider.generate_content(prompt)
                return response.strip()
            except UnicodeDecodeError:
                pass
            except Exception as e:
                logger.error(f"Error analyzing text file: {e}")

        # Default description for other files
        size_mb = file_size / (1024 * 1024)
        if size_mb < 1:
            size_str = f"{file_size / 1024:.1f} KB"
        else:
            size_str = f"{size_mb:.1f} MB"

        return f"{content_type or 'Unknown'} file, {size_str}"

    except Exception as e:
        logger.error(f"Error in file analysis: {e}")
        return None


@app.get("/file_thumbnail/{file_id:path}")
async def get_file_thumbnail(file_id: str, max_size: int = 200):
    """Get a thumbnail for an image file."""
    from urllib.parse import unquote

    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    try:
        # URL decode the file_id
        file_id = unquote(file_id)
        logger.info(f"Serving thumbnail for file: {file_id}")

        # Validate file_id format
        if not file_id.startswith("file:"):
            logger.error(f"Invalid file ID format: {file_id}")
            raise HTTPException(status_code=400, detail="Invalid file ID")

        # Extract the actual filename. It must be a bare name inside uploads/:
        # reject path separators and parent references so a crafted id cannot
        # read files outside the uploads directory.
        filename = file_id[len("file:"):]
        if (
            not filename
            or filename != os.path.basename(filename)
            or "\\" in filename
            or filename in (".", "..")
            or "\x00" in filename
        ):
            logger.error("Rejected thumbnail request with unsafe file id")
            raise HTTPException(status_code=400, detail="Invalid file ID")
        file_path = f"uploads/{filename}"

        logger.info(f"Looking for file at: {file_path}")

        if not os.path.exists(file_path):
            logger.error(f"File not found: {file_path}")
            raise HTTPException(status_code=404, detail=f"File not found: {filename}")

        # Determine MIME type from file extension
        file_ext = filename.split(".")[-1].lower() if "." in filename else ""
        mime_type_map = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "gif": "image/gif",
            "webp": "image/webp",
            "bmp": "image/bmp",
        }

        if file_ext not in mime_type_map:
            logger.error(f"Not a supported image type: {file_ext}")
            raise HTTPException(status_code=400, detail="Not a supported image file")

        mime_type = mime_type_map[file_ext]
        logger.info(f"Serving image: {file_path} as {mime_type}")
        return FileResponse(file_path, media_type=mime_type)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving thumbnail for {file_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/upload_file")
async def upload_file(
    chat_id: str,
    user_id: Optional[str] = None,
    file: UploadFile = File(...),
    current_user=Depends(get_current_user),
):
    """Upload a file and store it, creating a corresponding node in the knowledge graph.

    Requires a logged-in user. The uploader is always the authenticated user:
    the legacy ``user_id`` query parameter is ignored, so a caller cannot upload
    into someone else's chat by naming their id. The chat must be one the
    authenticated user currently has open.
    """
    import re

    from fastapi import HTTPException

    user_id = str(current_user.id)
    if not chat_id:
        raise HTTPException(status_code=400, detail="chat_id is required")

    # Security: File size limit (10MB)
    MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB in bytes

    # Security: Allowed file types
    ALLOWED_EXTENSIONS = {
        "txt",
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "csv",
        "jpg",
        "jpeg",
        "png",
        "gif",
        "bmp",
        "webp",
        "mp3",
        "wav",
        "mp4",
        "avi",
        "mov",
        "zip",
        "tar",
        "gz",
        "json",
        "xml",
        "yaml",
        "yml",
        "py",
        "js",
        "ts",
        "java",
        "c",
        "cpp",
        "h",
        "hpp",
        "html",
        "css",
        "md",
        "rst",
    }

    try:
        # 1. Security: Validate filename and sanitize
        if not file.filename:
            raise HTTPException(status_code=400, detail="No filename provided")

        # Remove any directory path from filename
        safe_original_name = os.path.basename(file.filename)
        # Remove any special characters that could be dangerous
        safe_original_name = re.sub(r"[^\w\s\-\.]", "_", safe_original_name)

        # Check file extension
        file_extension = (
            safe_original_name.split(".")[-1].lower()
            if "." in safe_original_name
            else ""
        )
        if not file_extension or file_extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"File type not allowed. Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            )

        # 2. Read file content and check size
        content = await file.read()
        file_size = len(content)

        if file_size > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File too large. Maximum size is {MAX_FILE_SIZE / (1024 * 1024)}MB",
            )

        if file_size == 0:
            raise HTTPException(status_code=400, detail="File is empty")

        # 3. Generate a unique filename and save
        unique_filename = f"{uuid.uuid4()}.{file_extension}"
        upload_dir = "uploads"
        if not os.path.exists(upload_dir):
            os.makedirs(upload_dir, mode=0o755)
        file_path = os.path.join(upload_dir, unique_filename)

        async with aiofiles.open(file_path, "wb") as out_file:
            await out_file.write(content)

        # 4. Create a File node in the knowledge graph
        file_node_id = f"file:{unique_filename}"
        file_node_properties = {
            "file_name": safe_original_name,
            "file_size": file_size,
            "file_type": file.content_type or f"application/{file_extension}",
            "storage_path": file_path,
            "upload_timestamp": datetime.utcnow().isoformat(),
        }

        # Get the knowledge repository
        if (
            not _connection_manager
            or not _connection_manager.repositories
            or user_id not in _connection_manager.repositories
            or chat_id not in _connection_manager.repositories[user_id]
        ):
            raise HTTPException(
                status_code=404,
                detail=f"No knowledge graph found for user {user_id} and chat {chat_id}",
            )

        repository = _connection_manager.repositories[user_id][chat_id]

        if not repository:
            raise HTTPException(
                status_code=500, detail="Knowledge repository not initialized"
            )

        try:
            await repository.add_node(
                node_id=file_node_id,
                node_type="File",
                label=safe_original_name,
                content=f"File uploaded to {file_path}",
                properties=file_node_properties,
            )

            # 5. Associate the file node with user and chat
            user_node_id = f"user:{user_id}"
            await repository.add_edge(
                source_id=user_node_id, target_id=file_node_id, edge_type="UPLOADED"
            )
            chat_node_id = f"chat:{chat_id}"
            await repository.add_edge(
                source_id=chat_node_id, target_id=file_node_id, edge_type="CONTAINS"
            )
            await repository.add_edge(
                source_id=f"chat:{chat_id}",
                target_id=file_node_id,
                edge_type="HAS_FILE",
            )

            # 6. Analyze file content and add description (async in background)
            file_description = await _analyze_file(
                file_path, safe_original_name, file.content_type, file_size, content
            )

            if file_description:
                # Update node with description
                file_node_properties["ai_description"] = file_description
                await repository.add_node(
                    node_id=file_node_id,
                    node_type="File",
                    label=safe_original_name,
                    content=f"File uploaded to {file_path}. AI Analysis: {file_description}",
                    properties=file_node_properties,
                )
                logger.info(f"Added AI description to file {safe_original_name}")

            logger.info(
                f"File uploaded successfully: {safe_original_name} -> {file_path} (node: {file_node_id})"
            )
            return {
                "file_id": file_node_id,
                "file_name": safe_original_name,
                "description": file_description,
            }

        except Exception as e:
            logger.error(f"Error creating file node in knowledge graph: {e}")
            # Clean up the file if knowledge graph operation fails
            try:
                os.remove(file_path)
            except Exception:
                pass
            raise HTTPException(
                status_code=500, detail=f"Error creating file node: {str(e)}"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading file: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- WebSocket Chat Logic ---


def _socket_open(websocket: WebSocket) -> bool:
    from starlette.websockets import WebSocketState

    return (
        websocket.client_state == WebSocketState.CONNECTED
        and websocket.application_state == WebSocketState.CONNECTED
    )


def _reply_socket(
    user_id: str, websocket: WebSocket, chat_id: Optional[str] = None
) -> WebSocket:
    """Socket a reply to a request received on ``websocket`` should be sent to.

    The requester when it is still connected. A user can have several sockets at once (a second
    tab, or a stale socket from a reload), so answering on some other socket would deliver a
    start_chat/switch_chat reply to a page that never asked and leave the asking page waiting.
    Only when the requester has gone (the client reconnected while the request was being
    handled) is another socket used, and then only one that has ``chat_id`` open; otherwise the
    requester is returned and the send fails harmlessly.
    """
    if _socket_open(websocket):
        return websocket
    manager = _connection_manager
    if manager and chat_id:
        on_chat = manager.sockets_for_chat(user_id, chat_id)
        if on_chat:
            return on_chat[-1]
    return websocket


@app.websocket("/ws/chat")
async def websocket_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(None, description="JWT authentication token"),
):
    """WebSocket endpoint with two-phase architecture:

    Phase 1: Initial connection and tool initialization
    Phase 2: Chat operations (start_chat, switch_chat, messages)
    """
    await websocket.accept()
    logger.info("Client connected to chat WebSocket.")

    user_id: Optional[str] = None
    current_chat_id: Optional[str] = None
    current_bot: Optional[AgentOrchestrator] = None
    current_bot_task: Optional[asyncio.Task] = None

    try:
        # Check server resources - only connection manager is needed at this point
        # Toolchain will be loaded lazily
        if _connection_manager is None:
            err = _startup_error or "Server resources not initialized"
            await websocket.send_text(
                WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(message=f"Server not ready: {err}"),
                ).to_text()
            )
            await websocket.close()
            return

        # ==================== PHASE 1: Initial Connection ====================

        # Wait for initial connect message
        raw_data = await websocket.receive_text()
        logger.info(f"Received initial message: {raw_data}")

        try:
            ws_msg = WSMessage.from_text(raw_data)
        except Exception as ve:
            await websocket.send_text(
                WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(message=f"Invalid message format: {ve}"),
                ).to_text()
            )
            await websocket.close()
            return

        # First message must be connect type
        if ws_msg.type != MessageType.connect:
            await websocket.send_text(
                WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(message="First message must be 'connect' type"),
                ).to_text()
            )
            await websocket.close()
            return

        # Handle session creation/reconnection
        connect_payload = ws_msg.data
        assert isinstance(connect_payload, ConnectPayload)

        # Get JWT token from query param or connect payload
        jwt_token = token or connect_payload.token

        # Authenticate user via JWT token
        from middleware.auth_middleware import get_user_from_websocket_token

        authenticated_user = None
        user_id = None

        if jwt_token:
            authenticated_user = await get_user_from_websocket_token(jwt_token)
            if authenticated_user:
                user_id = authenticated_user.id
                logger.info(
                    f"Authenticated user via JWT: {user_id} ({authenticated_user.username})"
                )
            else:
                await websocket.send_text(
                    WSMessage(
                        type=MessageType.error,
                        data=ErrorPayload(
                            message="Invalid or expired authentication token"
                        ),
                    ).to_text()
                )
                await websocket.close()
                return
        elif connect_payload.user_id:
            # Fallback to user_id for backward compatibility (deprecated)
            user_id = connect_payload.user_id
            logger.warning(f"Using deprecated user_id parameter: {user_id}")
        else:
            await websocket.send_text(
                WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(message="Authentication token is required"),
                ).to_text()
            )
            await websocket.close()
            return

        # Register connection with user_id (roles route admin-scope resource events)
        user_roles = await _load_user_roles(authenticated_user)
        _connection_manager.connect(
            user_id,
            websocket,
            roles=user_roles,
            authenticated=authenticated_user is not None,
        )

        # Initialize tools with progress updates (lazy loading on first connection)
        logger.info(f"[{user_id}] Initializing tools...")
        toolchain, tool_error = await _connection_manager.initialize_tools_for_user(
            user_id, websocket
        )

        if tool_error or not toolchain:
            error_msg = tool_error or "Failed to initialize tools"
            logger.error(f"[{user_id}] Tool initialization failed: {error_msg}")
            await websocket.send_text(
                WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(
                        message=f"Tool initialization failed: {error_msg}"
                    ),
                    user_id=user_id,
                ).to_text()
            )
            await websocket.close()
            return

        # Send ready message promptly; MCP discovery continues in the background.
        tools_loaded = 0
        if toolchain and toolchain._cached_tools is not None:
            tools_loaded = len(toolchain._cached_tools)
        logger.info(
            f"[{user_id}] User ready with {tools_loaded} tool(s) cached "
            f"(discovery may still be in progress), sending ready message"
        )
        await websocket.send_text(
            WSMessage(
                type=MessageType.ready,
                data=ReadyPayload(
                    tools_loaded=tools_loaded,
                ),
                user_id=user_id,
            ).to_text()
        )

        logger.info(f"[{user_id}] Phase 1 complete - user ready for chats")

        # ==================== PHASE 2: Chat Operations ====================

        # Track first message per chat for auto-naming
        first_message_processed = {}  # chat_id -> bool

        async def _deliver(text: str, chat_id: Optional[str]) -> None:
            """Send a frame for ``chat_id``: to this handler's own socket while it is still
            connected, plus any other socket that has the same chat open (a shared bot serves
            every tab on that chat). Never raises; dead sockets are dropped."""
            targets = [websocket] if _socket_open(websocket) else []
            targets += [
                ws
                for ws in _connection_manager.sockets_for_chat(user_id, chat_id)
                if ws not in targets
            ]
            await _connection_manager.send_to_sockets(user_id, targets, text)

        async def process_bot_message(user_message: str, file_id: Optional[str] = None):
            """Process a bot message and send the response."""
            # The socket may switch chats while this turn runs; route by the chat it began in.
            turn_bot = current_bot
            turn_chat_id = current_chat_id
            if not turn_bot or not turn_chat_id:
                await _deliver(
                    WSMessage(
                        type=MessageType.error,
                        data=ErrorPayload(
                            message="No active chat. Start a chat first."
                        ),
                        user_id=user_id,
                        chat_id=turn_chat_id,
                    ).to_text(),
                    turn_chat_id,
                )
                return

            try:
                file_info = f" (with file: {file_id})" if file_id else ""
                logger.info(
                    f"[{user_id}:{turn_chat_id}] Processing: {user_message[:50]}...{file_info}"
                )

                # Auto-generate chat name from first message if chat hasn't been named
                if not first_message_processed.get(turn_chat_id, False):
                    first_message_processed[turn_chat_id] = True

                    # Check if chat already has a custom name
                    should_generate_name = False
                    try:
                        from database.database import get_database_manager
                        from database.repository import KnowledgeRepository

                        db_manager = get_database_manager()
                        if not db_manager.engine:
                            await db_manager.connect()
                        repository = KnowledgeRepository(db_manager)

                        chat_node = await repository.get_chat(turn_chat_id)
                        if chat_node:
                            # Check if chat has a name
                            current_name = (
                                chat_node.properties.get("chat_name")
                                if chat_node.properties
                                else chat_node.label
                            )

                            # Only generate name if chat doesn't have one or has default name
                            if (
                                not current_name
                                or current_name.startswith("Chat ")
                                or current_name.startswith("New Chat")
                            ):
                                should_generate_name = True
                                logger.info(
                                    f"[{user_id}:{turn_chat_id}] Chat has no custom name, will auto-generate"
                                )
                            else:
                                logger.info(
                                    f"[{user_id}:{turn_chat_id}] Chat already has name '{current_name}', skipping auto-generation"
                                )
                        else:
                            # Chat doesn't exist yet, will be created with auto-name
                            should_generate_name = True
                    except Exception as e:
                        logger.warning(
                            f"[{user_id}:{turn_chat_id}] Error checking existing chat name: {e}"
                        )
                        # Default to generating name on error
                        should_generate_name = True

                    if should_generate_name:
                        # Generate chat name using LLM summarization
                        auto_name = None
                        try:
                            # Use LLM to generate a concise title
                            summarization_prompt = f"""Generate a brief, descriptive 3-5 word title for a chat conversation that starts with this message. 

Message: {user_message[:200]}

Respond with ONLY the title, no quotes or extra text. Keep it under 50 characters."""

                            logger.info(
                                f"[{user_id}:{turn_chat_id}] Requesting LLM chat name summary..."
                            )
                            summary_response = (
                                await turn_bot.provider.generate_content(
                                    summarization_prompt
                                )
                            )
                            auto_name = summary_response.strip()[
                                :50
                            ]  # Limit to 50 chars
                            logger.info(
                                f"[{user_id}:{turn_chat_id}] LLM-generated chat name: '{auto_name}'"
                            )
                        except Exception as e:
                            # Fallback to first 50 chars if LLM fails
                            logger.warning(
                                f"[{user_id}:{turn_chat_id}] LLM summarization failed: {e}, using fallback"
                            )
                            auto_name = user_message[:50].strip()
                            if len(user_message) > 50:
                                auto_name += "..."

                        # Update chat name in background
                        if auto_name:
                            try:
                                from database.database import get_database_manager
                                from database.repository import KnowledgeRepository

                                db_manager = get_database_manager()
                                if not db_manager.engine:
                                    await db_manager.connect()
                                repository = KnowledgeRepository(db_manager)

                                # Check if chat exists first
                                chat_node = await repository.get_chat(turn_chat_id)
                                if chat_node:
                                    await repository.update_chat_name(
                                        turn_chat_id, auto_name
                                    )
                                    await emit_resource_event(
                                        "chat",
                                        "updated",
                                        id=turn_chat_id,
                                        user_id=user_id,
                                    )
                                    logger.info(
                                        f"[{user_id}:{turn_chat_id}] Updated chat name to: '{auto_name}'"
                                    )
                                else:
                                    logger.warning(
                                        f"[{user_id}:{turn_chat_id}] Chat not found, skipping auto-name"
                                    )
                            except Exception as e:
                                logger.warning(
                                    f"[{user_id}:{turn_chat_id}] Failed to update chat name: {e}"
                                )

                try:
                    response = await turn_bot.send_message(
                        user_message, file_id=file_id
                    )
                finally:
                    # The user message is stored (and the reply too on success): the
                    # chat moved in the list, even when the turn itself failed.
                    await emit_resource_event("chat_list", "updated", user_id=user_id)
                if not (response or "").strip():
                    logger.warning(
                        f"[{user_id}:{turn_chat_id}] Model returned empty text; "
                        "sending fallback notice to client"
                    )
                    response = (
                        "I didn't produce a text reply for that turn. "
                        "This can happen with large tool sets — try asking again, "
                        "or ask for a specific tool category."
                    )
                logger.info(
                    f"[{user_id}:{turn_chat_id}] Sending response: {response[:50]}..."
                )
                await _deliver(
                    WSMessage(
                        type=MessageType.message,
                        data=ChatMessagePayload(text=response),
                        user_id=user_id,
                        chat_id=turn_chat_id,
                    ).to_text(),
                    turn_chat_id,
                )
            except Exception as e:
                error_msg = str(e)
                logger.error(
                    f"[{user_id}:{turn_chat_id}] Error processing message: {e}"
                )
                await _deliver(
                    WSMessage(
                        type=MessageType.error,
                        data=ErrorPayload(
                            message=f"Error processing message: {error_msg}"
                        ),
                        user_id=user_id,
                        chat_id=turn_chat_id,
                    ).to_text(),
                    turn_chat_id,
                )

        # Main message loop
        while True:
            raw_data = await websocket.receive_text()
            logger.info(f"[{user_id}] Received: {raw_data[:100]}...")

            try:
                ws_msg = WSMessage.from_text(raw_data)
            except Exception as ve:
                err = WSMessage(
                    type=MessageType.error,
                    data=ErrorPayload(message=f"Invalid message: {ve}"),
                    user_id=user_id,
                    chat_id=current_chat_id,
                )
                await websocket.send_text(err.to_text())
                continue

            if ws_msg.type == MessageType.start_chat:
                # Start or create a new chat
                payload = ws_msg.data
                assert isinstance(payload, StartChatPayload)
                logger.info(f"[{user_id}] Starting chat: {payload.chat_id}")

                try:
                    # Create/get bot for this chat
                    current_bot = await _connection_manager.create_bot_for_chat(
                        user_id=user_id,
                        chat_id=payload.chat_id,
                        chat_name=payload.chat_name,
                    )
                    current_chat_id = payload.chat_id
                    _connection_manager.bind_chat(user_id, websocket, current_chat_id)
                    model_name = getattr(
                        getattr(current_bot, "provider", None), "config", None
                    )
                    model_name = (
                        getattr(model_name, "model_name", None) if model_name else None
                    )

                    # Reply on the socket that asked; only if it is gone, use the active one.
                    send_ws = _reply_socket(user_id, websocket, payload.chat_id)
                    try:
                        await send_ws.send_text(
                            WSMessage(
                                type=MessageType.chat_ready,
                                data=ChatReadyPayload(
                                    chat_id=payload.chat_id,
                                    is_new=True,
                                    model=model_name,
                                ),
                                user_id=user_id,
                                chat_id=payload.chat_id,
                            ).to_text()
                        )
                        logger.info(f"[{user_id}:{current_chat_id}] Chat ready")
                    except Exception as send_exc:
                        logger.warning(
                            f"[{user_id}:{current_chat_id}] Failed to send chat_ready "
                            f"(client may have reconnected): {send_exc}"
                        )
                except Exception as e:
                    logger.error(f"[{user_id}] Error starting chat: {e}")
                    error_text = (
                        "Chat not found or not accessible"
                        if isinstance(e, PermissionError)
                        else f"Error starting chat: {e}"
                    )
                    send_ws = _reply_socket(user_id, websocket, payload.chat_id)
                    try:
                        await send_ws.send_text(
                            WSMessage(
                                type=MessageType.error,
                                data=ErrorPayload(message=error_text),
                                user_id=user_id,
                                chat_id=payload.chat_id,
                            ).to_text()
                        )
                    except Exception as send_exc:
                        logger.warning(
                            f"[{user_id}] Failed to send start_chat error: {send_exc}"
                        )

            elif ws_msg.type == MessageType.switch_chat:
                # Switch to a different chat
                payload = ws_msg.data
                assert isinstance(payload, SwitchChatPayload)
                logger.info(f"[{user_id}] Switching to chat: {payload.chat_id}")

                try:
                    # Get or create bot for this chat
                    current_bot = await _connection_manager.switch_chat(
                        user_id=user_id,
                        chat_id=payload.chat_id,
                    )
                    current_chat_id = payload.chat_id
                    _connection_manager.bind_chat(user_id, websocket, current_chat_id)
                    model_name = getattr(
                        getattr(current_bot, "provider", None), "config", None
                    )
                    model_name = (
                        getattr(model_name, "model_name", None) if model_name else None
                    )

                    send_ws = _reply_socket(user_id, websocket, payload.chat_id)
                    try:
                        await send_ws.send_text(
                            WSMessage(
                                type=MessageType.chat_ready,
                                data=ChatReadyPayload(
                                    chat_id=payload.chat_id,
                                    is_new=False,
                                    model=model_name,
                                ),
                                user_id=user_id,
                                chat_id=payload.chat_id,
                            ).to_text()
                        )
                        logger.info(f"[{user_id}:{current_chat_id}] Switched to chat")
                    except Exception as send_exc:
                        logger.warning(
                            f"[{user_id}:{current_chat_id}] Failed to send chat_ready "
                            f"after switch: {send_exc}"
                        )
                except Exception as e:
                    logger.error(f"[{user_id}] Error switching chat: {e}")
                    error_text = (
                        "Chat not found or not accessible"
                        if isinstance(e, PermissionError)
                        else f"Error switching chat: {e}"
                    )
                    send_ws = _reply_socket(user_id, websocket, payload.chat_id)
                    try:
                        await send_ws.send_text(
                            WSMessage(
                                type=MessageType.error,
                                data=ErrorPayload(message=error_text),
                                user_id=user_id,
                                chat_id=payload.chat_id,
                            ).to_text()
                        )
                    except Exception as send_exc:
                        logger.warning(
                            f"[{user_id}] Failed to send switch_chat error: {send_exc}"
                        )

            elif ws_msg.type == MessageType.message:
                # Regular chat message
                payload = ws_msg.data
                assert isinstance(payload, ChatMessagePayload)
                file_info = f" with file: {payload.file_id}" if payload.file_id else ""
                logger.info(
                    f"[{user_id}:{current_chat_id}] Received message: {payload.text[:50]}...{file_info}"
                )

                # If there's a current task, cancel it (new message cancels old)
                if current_bot_task and not current_bot_task.done():
                    logger.info(
                        f"[{user_id}:{current_chat_id}] Cancelling previous message"
                    )
                    current_bot_task.cancel()
                    try:
                        await current_bot_task
                    except asyncio.CancelledError:
                        logger.info(
                            f"[{user_id}:{current_chat_id}] Previous task cancelled"
                        )

                # Start processing in background (don't await)
                current_bot_task = asyncio.create_task(
                    process_bot_message(payload.text, payload.file_id)
                )

    except WebSocketDisconnect:
        logger.info(f"[{user_id}] Client disconnected.")
    except Exception as e:
        import traceback

        error_details = traceback.format_exc()
        logger.error(f"[{user_id}] Error in WebSocket: {e}")
        logger.error(f"[{user_id}] Traceback: {error_details}")
    finally:
        # Cancel any ongoing bot processing
        if current_bot_task and not current_bot_task.done():
            logger.info(f"[{user_id}] Cancelling ongoing bot task")
            current_bot_task.cancel()
            try:
                await current_bot_task
            except asyncio.CancelledError:
                pass

        # Disconnect but preserve bot instances for reconnection
        if user_id and _connection_manager:
            _connection_manager.disconnect(user_id, websocket)
        logger.info(f"[{user_id}] Connection closed (bot instances preserved).")


# --- Static Files (Web UI) ---
# Only mount static files if the build directory exists
# Try multiple paths to support both dev and Docker environments
BUILD_DIR_CANDIDATES = [
    "/app/agent/src/client/web_ui",  # Docker absolute path
    "src/client/web_ui",  # Relative from /app/agent working dir
    "agent/src/client/web_ui",  # Relative from /app
]

BUILD_DIR = None
for candidate in BUILD_DIR_CANDIDATES:
    if os.path.exists(candidate):
        BUILD_DIR = candidate
        break

if BUILD_DIR:
    logger.info(f"Frontend build directory found at {BUILD_DIR}, mounting static files")

    # Mount static files for assets (CSS, JS)
    static_dir = os.path.join(BUILD_DIR, "static")
    if os.path.exists(static_dir):
        app.mount("/static", StaticFiles(directory=static_dir), name="static_assets")

    # Serve other static files (like manifest.json, robots.txt, etc.)
    @app.get("/manifest.json")
    async def manifest():
        """Serve manifest.json."""
        return FileResponse(os.path.join(BUILD_DIR, "manifest.json"))

    @app.get("/robots.txt")
    async def robots():
        """Serve robots.txt."""
        return FileResponse(os.path.join(BUILD_DIR, "robots.txt"))

    @app.get("/favicon.ico")
    async def favicon():
        """Serve favicon."""
        return FileResponse(os.path.join(BUILD_DIR, "favicon.ico"))

    @app.get("/spark.svg")
    async def spark_logo():
        """Serve the Sparky mark (favicon and notification icon)."""
        return FileResponse(os.path.join(BUILD_DIR, "spark.svg"))

    @app.get("/robot-logo.svg")
    async def logo():
        """Serve logo."""
        return FileResponse(os.path.join(BUILD_DIR, "robot-logo.svg"))

    # Explicit root route for the main page
    @app.get("/")
    async def serve_root():
        """Serve the main index.html."""
        index_path = os.path.join(BUILD_DIR, "index.html")
        if not os.path.exists(index_path):
            logger.error(f"index.html not found at {index_path}")
            return {"error": "UI not available", "expected_path": index_path}
        return FileResponse(index_path)

    # Catch-all route for SPA - must be LAST
    # This handles all paths not matched above (like /chat/:chatId)
    # BUT exclude API routes to avoid intercepting backend endpoints
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """Serve index.html for all unmatched routes (SPA routing)."""
        # Don't serve SPA for API routes - let them 404 naturally
        if full_path.startswith("api/"):
            from fastapi import HTTPException

            raise HTTPException(
                status_code=404, detail=f"API endpoint not found: /{full_path}"
            )

        index_path = os.path.join(BUILD_DIR, "index.html")
        if not os.path.exists(index_path):
            logger.error(f"index.html not found at {index_path}")
            return {"error": "UI not available", "expected_path": index_path}
        return FileResponse(index_path)

else:
    logger.warning(
        f"Frontend build directory not found at {BUILD_DIR}. "
        "Run 'make build-ui deploy-ui' from the project root to build and deploy the frontend. "
        "API routes will still work, but the web UI will not be available."
    )
