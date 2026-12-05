"""Chat turns: one code path for the WebSocket handler and the MCP ``send_message`` tool.

``TurnRunner.run_turn`` runs one user message through a chat's agent and delivers the
frames: the bot's own callbacks stream tool-use, thought and token frames to every tab
that has the chat open, and the final reply (or an error) goes out through ``deliver``
(default: ``ConnectionManager.send_to_chat``).

Every running turn, whoever started it, is registered on the connection manager
(``turns``: ``(user_id, chat_id)`` -> task, plus ``turn_info`` / ``run_tasks``) and has a
run record (``run_id``, status, reply, error; Redis hash with a 1 hour TTL, in-process
fallback), which is what ``list_chats.running``, ``get_run`` and ``get_status`` read.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from events.resource_events import emit_resource_event
from models import (
    ChatMessagePayload,
    ErrorPayload,
    MessageType,
    StatusPayload,
    UserMessagePayload,
    WSMessage,
)

logger = logging.getLogger(__name__)

RUN_TTL_SECONDS = 60 * 60
MAX_TOOL_STEPS = 50

EMPTY_REPLY_FALLBACK = (
    "I didn't produce a text reply for that turn. "
    "This can happen with large tool sets — try asking again, "
    "or ask for a specific tool category."
)

Deliver = Callable[[str, Optional[str]], Awaitable[None]]


@dataclass
class TurnResult:
    run_id: str
    chat_id: str
    status: str  # "done" | "error" | "cancelled"
    reply: Optional[str] = None
    error: Optional[str] = None
    tool_steps: List[str] = field(default_factory=list)


@dataclass
class TurnInfo:
    """Live bookkeeping of one running turn (in-process only)."""

    run_id: str
    user_id: str
    chat_id: str
    started_at: float = field(default_factory=time.time)
    tool_steps: List[str] = field(default_factory=list)
    superseded: bool = False  # cancelled because a newer message took over the chat

    @property
    def latest_tool(self) -> Optional[str]:
        return self.tool_steps[-1] if self.tool_steps else None


class TurnBusy(Exception):
    """A turn is already running for this chat (``run_id`` is that turn)."""

    def __init__(self, run_id: str):
        super().__init__(f"a turn is already running (run {run_id})")
        self.run_id = run_id


@dataclass
class TurnHandle:
    run_id: str
    task: "asyncio.Task[TurnResult]"


class RunStore:
    """Run records: Redis hash ``sparky:run:<id>`` (1 hour TTL) with an in-process fallback."""

    PREFIX = "sparky:run:"
    RETRY_SECONDS = 30.0

    def __init__(self, ttl: int = RUN_TTL_SECONDS, use_redis: bool = True):
        self.ttl = ttl
        self.use_redis = use_redis
        self._memory: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._client: Any = None
        self._down_until = 0.0

    def _redis(self):
        if not self.use_redis or time.monotonic() < self._down_until:
            return None
        if self._client is None:
            try:
                import redis.asyncio as aioredis

                from commands.bus_config import get_redis_url

                self._client = aioredis.from_url(
                    get_redis_url(), socket_connect_timeout=0.5, socket_timeout=0.5
                )
            except Exception:
                self._down_until = time.monotonic() + self.RETRY_SECONDS
                return None
        return self._client

    def _purge(self) -> None:
        cutoff = time.time() - self.ttl
        for key in [k for k, (ts, _) in self._memory.items() if ts < cutoff]:
            self._memory.pop(key, None)

    async def save(self, record: Dict[str, Any]) -> None:
        self._purge()
        self._memory[record["run_id"]] = (time.time(), dict(record))
        client = self._redis()
        if client is None:
            return
        key = self.PREFIX + record["run_id"]
        try:
            await client.hset(
                key, mapping={k: json.dumps(v) for k, v in record.items()}
            )
            await client.expire(key, self.ttl)
        except Exception as exc:
            logger.debug("run store: redis unavailable (%s); using memory", exc)
            self._down_until = time.monotonic() + self.RETRY_SECONDS
            self._client = None

    async def load(self, run_id: str) -> Optional[Dict[str, Any]]:
        self._purge()
        hit = self._memory.get(run_id)
        if hit is not None:
            return dict(hit[1])
        client = self._redis()
        if client is None:
            return None
        try:
            raw = await client.hgetall(self.PREFIX + run_id)
        except Exception as exc:
            logger.debug("run store: redis unavailable (%s)", exc)
            self._down_until = time.monotonic() + self.RETRY_SECONDS
            self._client = None
            return None
        if not raw:
            return None
        out: Dict[str, Any] = {}
        for k, v in raw.items():
            k = k.decode() if isinstance(k, bytes) else k
            v = v.decode() if isinstance(v, bytes) else v
            try:
                out[k] = json.loads(v)
            except ValueError:
                out[k] = v
        return out


def _frame(
    mtype: MessageType, data: Any, user_id: str, chat_id: Optional[str]
) -> str:
    return WSMessage(type=mtype, data=data, user_id=user_id, chat_id=chat_id).to_text()


class TurnRunner:
    """Runs chat turns on a ``ConnectionManager`` (also created by it)."""

    def __init__(self, manager: Any, store: Optional[RunStore] = None):
        self.manager = manager
        self.store = store or RunStore()

    # -- public API -------------------------------------------------------------

    async def run_turn(
        self,
        user_id: str,
        chat_id: str,
        text: str,
        file_id: Optional[str] = None,
        source: Optional[Dict[str, Any]] = None,
        *,
        deliver: Optional[Deliver] = None,
        supersede: bool = False,
    ) -> TurnResult:
        """Start a turn and wait for it. Cancelling the caller cancels the turn."""
        handle = await self.start_turn(
            user_id,
            chat_id,
            text,
            file_id,
            source,
            deliver=deliver,
            supersede=supersede,
        )
        return await handle.task

    async def start_turn(
        self,
        user_id: str,
        chat_id: str,
        text: str,
        file_id: Optional[str] = None,
        source: Optional[Dict[str, Any]] = None,
        *,
        deliver: Optional[Deliver] = None,
        supersede: bool = False,
    ) -> TurnHandle:
        """Register and start a turn without waiting for it.

        With a turn already running for the chat: ``TurnBusy`` unless ``supersede`` (the
        old turn is cancelled first, as a new WebSocket message always did). Registration
        happens synchronously after the last await, so two callers cannot both start.
        """
        manager = self.manager
        key = (user_id, chat_id)
        while True:
            running = manager.turns.get(key)
            if running is None or running.done():
                break
            if not supersede:
                raise TurnBusy(manager.turn_info[key].run_id if key in manager.turn_info else "")
            logger.info("[%s:%s] Superseding the running turn", user_id, chat_id)
            old_info = manager.turn_info.get(key)
            if old_info is not None:
                old_info.superseded = True  # the new turn's frames end the typing state
            running.cancel()
            try:
                await running
            except asyncio.CancelledError:
                if asyncio.current_task() is not None and asyncio.current_task().cancelling():
                    raise
            except Exception:
                pass
        run_id = uuid.uuid4().hex
        info = TurnInfo(run_id=run_id, user_id=user_id, chat_id=chat_id)
        record = {
            "run_id": run_id,
            "user_id": user_id,
            "chat_id": chat_id,
            "status": "running",
            "reply": None,
            "error": None,
            "started_at": info.started_at,
            "finished_at": None,
            "source": source,
        }
        task = asyncio.create_task(
            self._run(info, record, text, file_id, source, deliver),
            name=f"turn-{run_id}",
        )
        manager.turns[key] = task
        manager.turn_info[key] = info
        manager.run_tasks[run_id] = task
        # A task cancelled before its first step never runs ``_run`` (so never its
        # ``finally``): the callback still releases the bookkeeping and saves the record.
        task.add_done_callback(
            lambda t, _i=info, _r=record: self._on_task_done(t, _i, _r)
        )
        return TurnHandle(run_id=run_id, task=task)

    def _touch(self, user_id: str) -> None:
        """Mark the user active (keeps the session out of cleanup; MCP-only users get one)."""
        try:
            self.manager.last_activity[user_id] = datetime.utcnow()
        except Exception:  # pragma: no cover - never break a turn over bookkeeping
            pass

    def _on_task_done(
        self, task: "asyncio.Task", info: TurnInfo, record: Dict[str, Any]
    ) -> None:
        manager = self.manager
        key = (info.user_id, info.chat_id)
        if manager.turns.get(key) is task:
            manager.turns.pop(key, None)
            manager.turn_info.pop(key, None)
        manager.run_tasks.pop(info.run_id, None)
        if record.get("status") == "running":
            # ``_run`` never reached its ``finally`` (cancelled before it started).
            record.update(status="cancelled", reply=None, error=None, finished_at=time.time())
            try:
                asyncio.get_running_loop().create_task(self.store.save(record))
            except RuntimeError:  # pragma: no cover - loop already closing
                pass

    async def get_record(self, run_id: str) -> Optional[Dict[str, Any]]:
        return await self.store.load(run_id)

    # -- internals --------------------------------------------------------------

    async def _run(
        self,
        info: TurnInfo,
        record: Dict[str, Any],
        text: str,
        file_id: Optional[str],
        source: Optional[Dict[str, Any]],
        deliver: Optional[Deliver],
    ) -> TurnResult:
        manager = self.manager
        user_id, chat_id = info.user_id, info.chat_id
        key = (user_id, chat_id)
        task = asyncio.current_task()
        status, reply, error = "error", None, None
        self._touch(user_id)

        async def send(frame: str) -> None:
            if deliver is not None:
                await deliver(frame, chat_id)
            else:
                await manager.send_to_chat(user_id, chat_id, frame)

        try:
            await self.store.save(record)
            try:
                bot = await self._get_bot(user_id, chat_id)
                file_info = f" (with file: {file_id})" if file_id else ""
                logger.info(
                    f"[{user_id}:{chat_id}] Processing message ({len(text)} chars){file_info}"
                )
                if source:
                    # Tabs that did not send this message learn about it before the turn
                    # starts, then see the streamed reply.
                    await manager.send_to_chat(
                        user_id,
                        chat_id,
                        _frame(
                            MessageType.user_message,
                            UserMessagePayload(text=text, source=source),
                            user_id,
                            chat_id,
                        ),
                    )
                await self._maybe_autoname(user_id, chat_id, bot, text)
                try:
                    if source:
                        response = await bot.send_message(
                            text, file_id=file_id, source=source
                        )
                    else:
                        response = await bot.send_message(text, file_id=file_id)
                finally:
                    # The user message is stored (and the reply too on success): the
                    # chat moved in the list, even when the turn itself failed.
                    await emit_resource_event("chat_list", "updated", user_id=user_id)
                if not (response or "").strip():
                    logger.warning(
                        f"[{user_id}:{chat_id}] Model returned empty text; "
                        "sending fallback notice to client"
                    )
                    response = EMPTY_REPLY_FALLBACK
                logger.info(
                    f"[{user_id}:{chat_id}] Sending response ({len(response)} chars)"
                )
                reply = response
                status = "done"
                await send(
                    _frame(
                        MessageType.message,
                        ChatMessagePayload(text=response),
                        user_id,
                        chat_id,
                    )
                )
            except Exception as e:
                error = str(e) or type(e).__name__
                if status == "done":
                    # The turn finished; only delivering the frame failed.
                    logger.warning(f"[{user_id}:{chat_id}] Failed to deliver reply: {e}")
                else:
                    logger.error(f"[{user_id}:{chat_id}] Error processing message: {e}")
                    await send(
                        _frame(
                            MessageType.error,
                            ErrorPayload(message=f"Error processing message: {error}"),
                            user_id,
                            chat_id,
                        )
                    )
                    reply = None
        except asyncio.CancelledError:
            status = "cancelled"
            if not info.superseded:
                # Tabs showing "typing" need a frame that ends the turn (`status` does).
                try:
                    await asyncio.shield(
                        asyncio.wait_for(
                            send(
                                _frame(
                                    MessageType.status,
                                    StatusPayload(message="The run was cancelled."),
                                    user_id,
                                    chat_id,
                                )
                            ),
                            5,
                        )
                    )
                except BaseException:
                    pass  # best effort
            raise
        finally:
            self._touch(user_id)
            record.update(
                status=status,
                reply=reply if status == "done" else None,
                error=error if status == "error" else None,
                finished_at=time.time(),
            )
            try:
                await asyncio.shield(self.store.save(record))
            except BaseException:  # pragma: no cover - never mask the turn's outcome
                pass
            if manager.turns.get(key) is task:
                manager.turns.pop(key, None)
                manager.turn_info.pop(key, None)
            manager.run_tasks.pop(info.run_id, None)
        return TurnResult(
            run_id=info.run_id,
            chat_id=chat_id,
            status=status,
            reply=reply if status == "done" else None,
            error=error if status == "error" else None,
            tool_steps=list(info.tool_steps),
        )

    async def _get_bot(self, user_id: str, chat_id: str) -> Any:
        """The chat's bot, created under the per-chat init lock (never creating the chat)."""
        manager = self.manager
        if chat_id not in (manager.bot_sessions.get(user_id) or {}):
            # A user who only uses MCP has no WebSocket that initialised tools yet.
            if user_id not in manager.langchain_toolchains:
                _toolchain, tool_error = await manager.initialize_tools_for_user(
                    user_id, None
                )
                if tool_error:
                    raise RuntimeError(f"Tool initialization failed: {tool_error}")
        async with manager._chat_init_lock(user_id, chat_id):
            return await manager._create_bot_for_chat_unlocked(
                user_id, chat_id, must_exist=True
            )

    async def _maybe_autoname(
        self, user_id: str, chat_id: str, bot: Any, user_message: str
    ) -> None:
        """Name a still-default-named chat from its first message (once per bot)."""
        if getattr(bot, "_auto_name_checked", False):
            return
        try:
            bot._auto_name_checked = True
        except Exception:  # pragma: no cover - exotic bot objects
            pass

        # Check if chat already has a custom name
        should_generate_name = False
        try:
            from database.database import get_database_manager
            from database.repository import KnowledgeRepository

            db_manager = get_database_manager()
            if not db_manager.engine:
                await db_manager.connect()
            repository = KnowledgeRepository(db_manager)

            chat_node = await repository.get_chat(chat_id)
            if chat_node:
                current_name = (
                    chat_node.properties.get("chat_name")
                    if chat_node.properties
                    else chat_node.label
                )
                # Only generate a name if the chat has none or the default one
                if (
                    not current_name
                    or current_name.startswith("Chat ")
                    or current_name.startswith("New Chat")
                ):
                    should_generate_name = True
                    logger.info(
                        f"[{user_id}:{chat_id}] Chat has no custom name, will auto-generate"
                    )
                else:
                    logger.info(
                        f"[{user_id}:{chat_id}] Chat already has name '{current_name}', "
                        "skipping auto-generation"
                    )
            else:
                should_generate_name = True
        except Exception as e:
            logger.warning(f"[{user_id}:{chat_id}] Error checking existing chat name: {e}")
            should_generate_name = True

        if not should_generate_name:
            return

        auto_name = None
        try:
            summarization_prompt = f"""Generate a brief, descriptive 3-5 word title for a chat conversation that starts with this message.

Message: {user_message[:200]}

Respond with ONLY the title, no quotes or extra text. Keep it under 50 characters."""
            logger.info(f"[{user_id}:{chat_id}] Requesting LLM chat name summary...")
            summary_response = await bot.provider.generate_content(summarization_prompt)
            auto_name = summary_response.strip()[:50]
            logger.info(f"[{user_id}:{chat_id}] LLM-generated chat name: '{auto_name}'")
        except Exception as e:
            logger.warning(
                f"[{user_id}:{chat_id}] LLM summarization failed: {e}, using fallback"
            )
            auto_name = user_message[:50].strip()
            if len(user_message) > 50:
                auto_name += "..."

        if not auto_name:
            return
        try:
            from database.database import get_database_manager
            from database.repository import KnowledgeRepository

            db_manager = get_database_manager()
            if not db_manager.engine:
                await db_manager.connect()
            repository = KnowledgeRepository(db_manager)
            chat_node = await repository.get_chat(chat_id)
            if chat_node:
                await repository.update_chat_name(chat_id, auto_name)
                await emit_resource_event(
                    "chat", "updated", id=chat_id, user_id=user_id
                )
                logger.info(f"[{user_id}:{chat_id}] Updated chat name to: '{auto_name}'")
            else:
                logger.warning(f"[{user_id}:{chat_id}] Chat not found, skipping auto-name")
        except Exception as e:
            logger.warning(f"[{user_id}:{chat_id}] Failed to update chat name: {e}")
