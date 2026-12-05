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
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from events.resource_events import emit_resource_event
from models import (
    ApprovalAction,
    ApprovalRequestPayload,
    ApprovalResolvedPayload,
    ChatMessagePayload,
    ErrorPayload,
    MessageType,
    StatusPayload,
    UserMessagePayload,
    WSMessage,
)
from sparky.agent_runtime import MAX_AUTO_REJECTS, NO_APPROVER_MESSAGE  # noqa: E402,F401

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("sparky.approvals")

APPROVAL_RECORD_TTL_SECONDS = 24 * 60 * 60  # Redis cleanup only; expiry is ``expires_at``
NEW_MESSAGE_REJECTION = "user sent a new message"

RUN_TTL_SECONDS = 60 * 60
MAX_TOOL_STEPS = 50
PAUSE_SETTLE_SECONDS = 10.0  # how long a decision waits for the pausing turn to finish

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
    status: str  # "done" | "error" | "cancelled" | "awaiting_approval"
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


class ApprovalError(Exception):
    """A decision was refused (``code``: not_found, run_mismatch, invalid, expired)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ApprovalStore:
    """Pending approvals, one per ``(user, chat)``: Redis (survives a restart) plus memory.

    Claiming is atomic: ``locked`` serializes the callers of one process and ``pop``
    deletes with Redis ``GETDEL``, so across processes exactly one caller gets the
    record. With Redis reachable it is the authority (memory is a cache); a record
    that never reached Redis lives in memory only.
    """

    PREFIX = "sparky:approval:"

    def __init__(self, runner: "TurnRunner"):
        self._runner = runner
        self._memory: Dict[str, Dict[str, Any]] = {}
        self._memory_only: set = set()
        self._locks: Dict[str, asyncio.Lock] = {}

    @property
    def _runs(self) -> RunStore:
        return self._runner.store

    @classmethod
    def _key(cls, user_id: str, chat_id: str) -> str:
        return f"{cls.PREFIX}{user_id}:{chat_id}"

    def locked(self, user_id: str, chat_id: str) -> asyncio.Lock:
        """The per-(user, chat) lock: ``async with store.locked(u, c):`` around a
        load / validate / ``pop`` sequence (use ``pop`` only with the lock held)."""
        return self._locks.setdefault(self._key(user_id, chat_id), asyncio.Lock())

    async def save(self, record: Dict[str, Any]) -> None:
        key = self._key(record["user_id"], record["chat_id"])
        self._memory[key] = dict(record)
        client = self._runs._redis()
        if client is not None:
            try:
                await client.set(key, json.dumps(record), ex=APPROVAL_RECORD_TTL_SECONDS)
                self._memory_only.discard(key)
                return
            except Exception as exc:
                logger.debug("approval store: redis unavailable (%s); using memory", exc)
        self._memory_only.add(key)

    async def load(self, user_id: str, chat_id: str) -> Optional[Dict[str, Any]]:
        key = self._key(user_id, chat_id)
        hit = self._memory.get(key)
        if hit is not None:
            return dict(hit)
        client = self._runs._redis()
        if client is None:
            return None
        try:
            raw = await client.get(key)
        except Exception:
            return None
        if not raw:
            return None
        try:
            record = json.loads(raw)
        except ValueError:
            return None
        self._memory[key] = dict(record)
        return record

    async def pop(self, user_id: str, chat_id: str) -> Optional[Dict[str, Any]]:
        """Claim and delete the record (call with ``locked`` held); None if already claimed."""
        key = self._key(user_id, chat_id)
        mine = self._memory.pop(key, None)
        memory_only = key in self._memory_only
        self._memory_only.discard(key)
        client = None if memory_only else self._runs._redis()
        if client is None:
            return mine
        try:
            raw = await client.getdel(key)  # atomic: only one process gets the value
        except Exception:
            try:
                await client.delete(key)
            except Exception:
                pass
            return mine
        if not raw:
            return None  # another process claimed it (or it is gone)
        try:
            return json.loads(raw)
        except ValueError:
            return None

    async def claim(self, user_id: str, chat_id: str) -> Optional[Dict[str, Any]]:
        """``pop`` under the lock (for callers that do not validate first)."""
        async with self.locked(user_id, chat_id):
            return await self.pop(user_id, chat_id)

    async def all_records(self) -> List[Dict[str, Any]]:
        records = {k: dict(v) for k, v in self._memory.items()}
        client = self._runs._redis()
        if client is not None:
            try:
                async for key in client.scan_iter(match=self.PREFIX + "*", count=100):
                    key = key.decode() if isinstance(key, bytes) else key
                    if key in records:
                        continue
                    raw = await client.get(key)
                    if raw:
                        records[key] = json.loads(raw)
            except Exception:
                pass
        return list(records.values())


def _command_of(action: Dict[str, Any]) -> str:
    args = action.get("args") or {}
    cmd = args.get("command")
    return cmd if isinstance(cmd, str) else json.dumps(args, sort_keys=True, default=str)


def _audit(event: str, record: Dict[str, Any], decision: Optional[str] = None, by: Optional[str] = None) -> None:
    """One structured log line per request/decision: who, chat, command hash + head."""
    commands = [_command_of(a) for a in record.get("actions") or []]
    joined = "\n".join(commands)
    audit_logger.info(
        "approval %s user=%s chat=%s run=%s decision=%s by=%s actions=%d cmd_sha256=%s cmd=%r",
        event,
        record.get("user_id"),
        record.get("chat_id"),
        record.get("run_id"),
        decision,
        by or record.get("user_id"),
        len(commands),
        hashlib.sha256(joined.encode()).hexdigest()[:16],
        joined[:200],
    )


def _iso(ts: float) -> str:
    return datetime.utcfromtimestamp(ts).isoformat(timespec="seconds") + "Z"


def _frame(
    mtype: MessageType, data: Any, user_id: str, chat_id: Optional[str]
) -> str:
    return WSMessage(type=mtype, data=data, user_id=user_id, chat_id=chat_id).to_text()


class TurnRunner:
    """Runs chat turns on a ``ConnectionManager`` (also created by it)."""

    def __init__(self, manager: Any, store: Optional[RunStore] = None):
        self.manager = manager
        self.store = store or RunStore()
        self.approvals = ApprovalStore(self)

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
        origin: Optional[Any] = None,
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
            origin=origin,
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
        origin: Optional[Any] = None,
    ) -> TurnHandle:
        """Register and start a turn without waiting for it.

        With a turn already running for the chat: ``TurnBusy`` unless ``supersede`` (the
        old turn is cancelled first, as a new WebSocket message always did). Registration
        happens synchronously after the last await, so two callers cannot both start.
        """
        manager = self.manager
        key = (user_id, chat_id)
        # A paused turn waiting for approval is closed (its actions rejected) first.
        await self.reject_pending(user_id, chat_id, NEW_MESSAGE_REJECTION, "superseded")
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
            self._run(info, record, text, file_id, source, deliver, origin=origin),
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
        resume: Optional[List[Dict[str, Any]]] = None,
        *,
        claimed: Optional[Dict[str, Any]] = None,
        announce: Optional[str] = None,
        origin: Optional[Any] = None,
    ) -> TurnResult:
        """Run a turn, or (``resume``) continue the one paused on ``claimed``.

        ``announce`` is the ``approval_resolved`` frame, sent to the chat's tabs before
        the resumed turn streams anything.
        """
        manager = self.manager
        user_id, chat_id = info.user_id, info.chat_id
        key = (user_id, chat_id)
        task = asyncio.current_task()
        status, reply, error = "error", None, None
        bot: Any = None
        resume_started = False
        self._touch(user_id)

        async def send(frame: str) -> None:
            if deliver is not None:
                await deliver(frame, chat_id)
            else:
                await manager.send_to_chat(user_id, chat_id, frame)

        try:
            await self.store.save(record)
            if announce is not None:
                try:
                    await manager.send_to_chat(user_id, chat_id, announce)
                except Exception as exc:  # the turn runs regardless
                    logger.warning("[%s:%s] Could not announce the decision: %s", user_id, chat_id, exc)
            try:
                bot = await self._get_bot(user_id, chat_id)
                file_info = f" (with file: {file_id})" if file_id else ""
                logger.info(
                    f"[{user_id}:{chat_id}] Processing message ({len(text)} chars){file_info}"
                    if resume is None
                    else f"[{user_id}:{chat_id}] Resuming after approval (run {info.run_id})"
                )
                if resume is None and (source or origin is not None):
                    # Tabs that did not send this message learn about it before the turn
                    # starts, then see the streamed reply. ``origin`` is the sending
                    # socket (a web tab): it already shows the message, so it is skipped.
                    announce_user = _frame(
                        MessageType.user_message,
                        UserMessagePayload(text=text, source=source),
                        user_id,
                        chat_id,
                    )
                    if origin is None:
                        await manager.send_to_chat(user_id, chat_id, announce_user)
                    else:
                        others = [
                            ws
                            for ws in manager.sockets_for_chat(user_id, chat_id)
                            if ws is not origin
                        ]
                        if others:
                            await manager.send_to_sockets(user_id, others, announce_user)
                if resume is None:
                    await self._maybe_autoname(user_id, chat_id, bot, text)
                try:
                    if resume is not None:
                        resume_started = True
                        response = await bot.resume_approval(
                            resume,
                            source=source,
                            anchor=(claimed or {}).get("anchor"),
                        )
                    elif source:
                        response = await bot.send_message(
                            text, file_id=file_id, source=source
                        )
                    else:
                        response = await bot.send_message(text, file_id=file_id)
                    # The agent may pause for approval (again). Turns without an
                    # approver (MCP) reject and let the agent carry on.
                    rejects = 0
                    while isinstance(getattr(bot, "pending_interrupt", None), dict):
                        pending = bot.pending_interrupt
                        if source and source.get("kind") == "mcp" and rejects < MAX_AUTO_REJECTS:
                            rejects += 1
                            decisions = self._auto_reject(
                                info, record, pending, NO_APPROVER_MESSAGE, source
                            )
                            response = await bot.resume_approval(
                                decisions, source=source, anchor=pending.get("anchor")
                            )
                            continue
                        if source and source.get("kind") == "mcp":
                            await bot.abandon_approval(NO_APPROVER_MESSAGE)
                            raise RuntimeError("too many rejected approval requests")
                        await self._request_approval(info, record, pending, source, send)
                        status = "awaiting_approval"
                        break
                finally:
                    # The user message is stored (and the reply too on success): the
                    # chat moved in the list, even when the turn itself failed.
                    await emit_resource_event("chat_list", "updated", user_id=user_id)
                if status == "awaiting_approval":
                    return TurnResult(
                        run_id=info.run_id,
                        chat_id=chat_id,
                        status=status,
                        tool_steps=list(info.tool_steps),
                    )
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
                restored = False
                if status != "done":
                    restored = await self._settle_failed_turn(
                        info, record, bot, claimed if not resume_started else None, send
                    )
                if restored:
                    # The resume never reached the agent: it is paused again and the
                    # request is pending (and shown) again.
                    status = "awaiting_approval"
                    logger.error(f"[{user_id}:{chat_id}] Could not resume after approval: {e}")
                    await send(
                        _frame(
                            MessageType.error,
                            ErrorPayload(
                                message=f"Could not resume: {error}. The approval request is pending again."
                            ),
                            user_id,
                            chat_id,
                        )
                    )
                elif status == "done":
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
                finished_at=None if status == "awaiting_approval" else time.time(),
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

    # -- approvals --------------------------------------------------------------

    def _auto_reject(
        self,
        info: TurnInfo,
        record: Dict[str, Any],
        pending: Dict[str, Any],
        message: str,
        source: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Reject every pending action (nobody can approve); noted on the run record."""
        actions = pending.get("actions") or []
        pseudo = {"user_id": info.user_id, "chat_id": info.chat_id, "run_id": info.run_id, "actions": actions}
        _audit("decision", pseudo, decision="auto_rejected", by=f"system ({source.get('client') if source else 'none'})")
        log = record.setdefault("approvals", [])
        for action in actions:
            log.append(
                {
                    "decision": "rejected",
                    "by": "system",
                    "reason": message,
                    "action": action.get("name"),
                    "command": _command_of(action)[:200],
                    "at": time.time(),
                }
            )
        return [{"type": "reject", "message": message} for _ in actions]

    async def _request_approval(
        self,
        info: TurnInfo,
        record: Dict[str, Any],
        pending: Dict[str, Any],
        source: Optional[Dict[str, Any]],
        send: Callable[[str], Awaitable[None]],
    ) -> None:
        """Persist the pending request and show it to the user's tabs.

        Every pause gets its own ``approval_id`` (a resumed turn keeps its ``run_id``,
        so a second command of the same run is a new request). A request frame that
        cannot be delivered is not an error: the request stays pending and is replayed
        when a tab opens the chat.
        """
        from sparky.agent_runtime import approval_ttl_seconds

        now = time.time()
        pending_record = {
            "approval_id": uuid.uuid4().hex,
            "run_id": info.run_id,
            "user_id": info.user_id,
            "chat_id": info.chat_id,
            "actions": pending.get("actions") or [],
            "anchor": pending.get("anchor"),
            "created_at": now,
            "expires_at": now + approval_ttl_seconds(),
            "source": source,
        }
        await self.approvals.save(pending_record)
        _audit("request", pending_record)
        try:
            await send(self._request_frame(pending_record))
        except Exception as exc:
            logger.warning(
                "[%s:%s] Could not send the approval request (it stays pending): %s",
                info.user_id,
                info.chat_id,
                exc,
            )

    async def _settle_failed_turn(
        self,
        info: TurnInfo,
        record: Dict[str, Any],
        bot: Any,
        claimed: Optional[Dict[str, Any]],
        send: Callable[[str], Awaitable[None]],
    ) -> bool:
        """Keep the graph and the pending record consistent after a turn failed.

        ``claimed`` (a resume that never reached the agent): the request is put back and
        shown again, returns True. Otherwise a pause this turn left behind (for example
        after an error while requesting approval) is closed with a rejection and its
        record dropped.
        """
        try:
            if claimed is not None:
                await self.approvals.save(claimed)
                record["status"] = "awaiting_approval"
                _audit("request", claimed, decision="restored")
                try:
                    await send(self._request_frame(claimed))
                except Exception:
                    pass  # still pending; replayed when a tab opens the chat
                return True
            if bot is not None and isinstance(getattr(bot, "pending_interrupt", None), dict):
                await self.approvals.claim(info.user_id, info.chat_id)
                await bot.abandon_approval("The turn failed; the command was not run")
        except Exception as exc:  # pragma: no cover - best effort
            logger.warning("[%s:%s] Could not settle the failed turn: %s", info.user_id, info.chat_id, exc)
        return False

    @staticmethod
    def _request_frame(pending_record: Dict[str, Any]) -> str:
        return _frame(
            MessageType.approval_request,
            ApprovalRequestPayload(
                run_id=pending_record["run_id"],
                approval_id=pending_record["approval_id"],
                actions=[ApprovalAction(**a) for a in pending_record["actions"]],
                expires_at=_iso(pending_record["expires_at"]),
            ),
            pending_record["user_id"],
            pending_record["chat_id"],
        )

    async def pending_approval(
        self, user_id: str, chat_id: str
    ) -> Optional[Dict[str, Any]]:
        """The chat's live pending approval; an expired one is rejected first (lazily)."""
        record = await self.approvals.load(user_id, chat_id)
        if record is None:
            return None
        if time.time() >= record["expires_at"]:
            await self.reject_pending(user_id, chat_id, "approval expired", "expired")
            return None
        return record

    async def reconcile_run(self, record: Dict[str, Any]) -> Dict[str, Any]:
        """A run record that says ``awaiting_approval`` must have a live pending request.

        Without one (rejected elsewhere, lost) the run is reported ``cancelled``; with an
        overdue one ``expired``.
        """
        if record.get("status") != "awaiting_approval":
            return record
        pending = await self.approvals.load(record.get("user_id"), record.get("chat_id"))
        if pending is None or pending.get("run_id") != record.get("run_id"):
            return {**record, "status": "cancelled"}
        if time.time() >= pending["expires_at"]:
            return {**record, "status": "expired"}
        return record

    async def replay_pending(
        self, user_id: str, chat_id: str, send: Callable[[str], Awaitable[None]]
    ) -> bool:
        """Send the chat's pending request (if any) to one socket (open / switch / reconnect)."""
        record = await self.pending_approval(user_id, chat_id)
        if record is None:
            return False
        await send(self._request_frame(record))
        return True

    async def reject_pending(
        self, user_id: str, chat_id: str, message: str, resolution: str
    ) -> bool:
        """Close a paused turn: nothing runs, every tool call gets a rejected result.

        Used for a new user message (``superseded``) and for an expired request.
        The thread stays valid (see ``abandon_pending``); no model call is made. Claims
        the record first, so it cannot race a decision for the same request.
        """
        record = await self.approvals.claim(user_id, chat_id)
        if record is None:
            return False
        _audit("decision", record, decision=resolution, by="system")
        try:
            bot = await self._get_bot(user_id, chat_id)
            await bot.abandon_approval(message)
        except Exception as exc:
            logger.warning("[%s:%s] Could not close the paused turn: %s", user_id, chat_id, exc)
        run = await self.store.load(record["run_id"])
        if run is not None and run.get("status") == "awaiting_approval":
            run.update(status="cancelled", finished_at=time.time())
            run.setdefault("approvals", []).append(
                {"decision": "rejected", "by": "system", "reason": message, "at": time.time()}
            )
            await self.store.save(run)
        await self.manager.send_to_chat(
            user_id,
            chat_id,
            _frame(
                MessageType.approval_resolved,
                ApprovalResolvedPayload(
                    run_id=record["run_id"],
                    approval_id=record["approval_id"],
                    resolution=resolution,
                    message=message,
                ),
                user_id,
                chat_id,
            ),
        )
        return True

    async def expire_overdue(self) -> int:
        """Reject every pending approval past its expiry (periodic sweep)."""
        count = 0
        now = time.time()
        for record in await self.approvals.all_records():
            if now >= record.get("expires_at", now + 1):
                if await self.reject_pending(
                    record["user_id"], record["chat_id"], "approval expired", "expired"
                ):
                    count += 1
        return count

    async def resume_turn(
        self,
        user_id: str,
        chat_id: str,
        run_id: str,
        approval_id: str,
        decisions: List[Dict[str, Any]],
        *,
        deliver: Optional[Deliver] = None,
    ) -> TurnHandle:
        """Apply the user's decisions to the chat's pending approval and continue the turn.

        The caller is the chat's owner (the pending record is keyed by user and chat),
        ``run_id`` must be the run that is waiting and ``approval_id`` the pause being
        answered (a run that pauses twice has two). Raises ``ApprovalError``.

        Load, validation and claim run under the chat's approval lock and the claim is
        atomic, so two tabs answering at once resume the turn exactly once; the resumed
        turn is registered on the manager before anything else is awaited.
        """
        expired = False
        # A fast client can answer while the turn that paused is still finishing (its
        # task ends right after it sent the request): let it end first.
        pausing = self.manager.turns.get((user_id, chat_id))
        if pausing is not None and not pausing.done() and pausing is not asyncio.current_task():
            await asyncio.wait({pausing}, timeout=PAUSE_SETTLE_SECONDS)
        async with self.approvals.locked(user_id, chat_id):
            record = await self.approvals.load(user_id, chat_id)
            if record is None or record.get("user_id") != user_id:
                raise ApprovalError("not_found", "No approval is pending for this chat")
            if record["run_id"] != run_id or record.get("approval_id") != approval_id:
                raise ApprovalError("run_mismatch", "That approval request is no longer current")
            actions = record["actions"]
            if time.time() >= record["expires_at"]:
                expired = True
            elif len(decisions) != len(actions) or any(
                d.get("type") not in ("approve", "reject") for d in decisions
            ):
                raise ApprovalError("invalid", "One approve or reject decision per action is required")
            else:
                running = self.manager.turns.get((user_id, chat_id))
                if running is not None and not running.done():
                    raise ApprovalError("invalid", "A turn is already running in this chat")
                clean = [
                    {"type": "approve"}
                    if d["type"] == "approve"
                    else {
                        "type": "reject",
                        **({"message": str(d["message"])[:500]} if d.get("message") else {}),
                    }
                    for d in decisions
                ]
                run = await self.store.load(run_id) or {
                    "run_id": run_id, "user_id": user_id, "chat_id": chat_id,
                    "started_at": time.time(), "source": record.get("source"),
                }
                claimed = await self.approvals.pop(user_id, chat_id)
                if claimed is None or claimed.get("approval_id") != approval_id:
                    if claimed is not None:  # a newer request took its place: put it back
                        await self.approvals.save(claimed)
                    raise ApprovalError("not_found", "No approval is pending for this chat")
                # No await from here to the turn's registration (``_start_resume``).
                approved = all(d["type"] == "approve" for d in clean)
                _audit("decision", claimed, decision="approved" if approved else "denied")
                run.setdefault("approvals", []).extend(
                    {
                        "decision": "approved" if d["type"] == "approve" else "rejected",
                        "by": "user",
                        "reason": d.get("message"),
                        "command": _command_of(a)[:200],
                        "at": time.time(),
                    }
                    for a, d in zip(actions, clean)
                )
                run.update(status="running", reply=None, error=None, finished_at=None)
                announce = _frame(
                    MessageType.approval_resolved,
                    ApprovalResolvedPayload(
                        run_id=run_id,
                        approval_id=approval_id,
                        resolution="approved" if approved else "denied",
                    ),
                    user_id,
                    chat_id,
                )
                return self._start_resume(
                    user_id, chat_id, run, clean, claimed, deliver, announce
                )
        if expired:
            await self.reject_pending(user_id, chat_id, "approval expired", "expired")
            raise ApprovalError("expired", "The approval request expired")
        raise ApprovalError("not_found", "No approval is pending for this chat")  # pragma: no cover

    def _start_resume(
        self,
        user_id: str,
        chat_id: str,
        run: Dict[str, Any],
        decisions: List[Dict[str, Any]],
        claimed: Dict[str, Any],
        deliver: Optional[Deliver],
        announce: str,
    ) -> TurnHandle:
        """Register the resumed turn synchronously (no await: the claim is already made)."""
        manager = self.manager
        key = (user_id, chat_id)
        run_id = run["run_id"]
        info = TurnInfo(run_id=run_id, user_id=user_id, chat_id=chat_id)
        task = asyncio.create_task(
            self._run(
                info,
                run,
                "",
                None,
                claimed.get("source"),
                deliver,
                resume=decisions,
                claimed=claimed,
                announce=announce,
            ),
            name=f"turn-{run_id}",
        )
        manager.turns[key] = task
        manager.turn_info[key] = info
        manager.run_tasks[run_id] = task
        task.add_done_callback(lambda t, _i=info, _r=run: self._on_task_done(t, _i, _r))
        return TurnHandle(run_id=run_id, task=task)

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
