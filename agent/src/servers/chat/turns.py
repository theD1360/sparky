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
import os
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
from sparky.turn_notes import CURRENT_TURN, TurnControl, shielded_cleanup

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("sparky.approvals")

APPROVAL_RECORD_TTL_SECONDS = 24 * 60 * 60  # Redis cleanup only; expiry is ``expires_at``
NEW_MESSAGE_REJECTION = "user sent a new message"

RUN_TTL_SECONDS = 60 * 60
MAX_TOOL_STEPS = 50
PAUSE_SETTLE_SECONDS = 10.0  # how long a decision waits for the pausing turn to finish
DEFAULT_TURN_TIMEOUT_SECONDS = 30 * 60  # SPARKY_TURN_TIMEOUT_SECONDS; 0 disables
DEFAULT_RESEARCH_TIMEOUT_SECONDS = 3 * 60 * 60  # SPARKY_RESEARCH_TIMEOUT_SECONDS; 0 disables
CANCEL_SETTLE_SECONDS = 10.0  # how long a stop / shutdown waits for the turn to clean up
STOP_REJECTION = "the user pressed stop"
UNRECORDED_MESSAGE = (
    "Your last message did not reach the assistant: it was stopped while the chat was "
    "starting. Please send it again."
)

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
    # Why the turn is being cancelled (superseded, stopped, shutdown, timeout); the
    # provider reads it from the same object (see ``sparky.turn_notes``).
    control: TurnControl = field(default_factory=TurnControl)
    timer: Any = None  # the turn-timeout handle
    kind: str = "chat"  # "chat" | "research" | "mcp": which time limit applies (see ``_timeout_for``)
    # What a turn cancelled before its own code ran needs to record the question.
    text: str = ""
    file_id: Optional[str] = None
    source: Optional[Dict[str, Any]] = None
    resume: bool = False
    began: bool = False  # ``_run`` started
    ending: bool = False  # the turn's last frame is out (or going out): no longer "working"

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


_TARGET_ARG_KEYS = ("file_path", "path", "repo_path")


def _command_of(action: Dict[str, Any]) -> str:
    """The audit string of one action.

    Shell ``execute``: the command itself. Anything else: ``"<tool> <target>"`` (the
    file / repository path comes first so it survives the callers' 200-character cut)
    followed by the remaining arguments, truncated.
    """
    args = action.get("args") or {}
    name = action.get("name")
    cmd = args.get("command")
    if isinstance(cmd, str) and name in (None, "execute"):
        return cmd
    target_key = next((k for k in _TARGET_ARG_KEYS if isinstance(args.get(k), str)), None)
    rest = {k: v for k, v in args.items() if k != target_key}
    head = f"{name or 'action'}"
    if target_key:
        head += f" {args[target_key]}"
    return f"{head} {json.dumps(rest, sort_keys=True, default=str)[:200]}"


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


def turn_timeout_seconds() -> float:
    """``SPARKY_TURN_TIMEOUT_SECONDS``: a turn running longer is cancelled (0 disables)."""
    try:
        return float(os.getenv("SPARKY_TURN_TIMEOUT_SECONDS", DEFAULT_TURN_TIMEOUT_SECONDS))
    except ValueError:
        return float(DEFAULT_TURN_TIMEOUT_SECONDS)


def research_timeout_seconds() -> float:
    """``SPARKY_RESEARCH_TIMEOUT_SECONDS``: limit of a ``/research`` run (0 disables)."""
    try:
        return float(os.getenv("SPARKY_RESEARCH_TIMEOUT_SECONDS", DEFAULT_RESEARCH_TIMEOUT_SECONDS))
    except ValueError:
        return float(DEFAULT_RESEARCH_TIMEOUT_SECONDS)


def _kind_of(text: str, source: Optional[Dict[str, Any]]) -> str:
    """Which limit a new turn gets. MCP runs have none (as before turns were limited),
    ``/research`` has its own, every other (interactive) turn the chat limit."""
    if isinstance(source, dict) and source.get("kind") == "mcp":
        return "mcp"
    from sparky.agent_orchestrator import RESEARCH_PREFIX

    stripped = (text or "").lstrip()
    if stripped[: len(RESEARCH_PREFIX)].lower() == RESEARCH_PREFIX:
        return "research"
    return "chat"


def _timeout_for(kind: str) -> float:
    if kind == "mcp":
        return 0.0
    return research_timeout_seconds() if kind == "research" else turn_timeout_seconds()


def _cancelled_text(reason: Optional[str]) -> str:
    return {
        "chat_deleted": "The run was cancelled: the chat was deleted.",
        "stopped": "The run was cancelled: you pressed stop.",
        "shutdown": "The run was cancelled: the server was shutting down.",
        "timeout": "The run was cancelled: it ran longer than the time limit.",
    }.get(reason or "", "The run was cancelled.")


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
        self._frame_locks: Dict[Tuple[str, str], asyncio.Lock] = {}
        self._background: set = set()  # clean-up tasks that outlive the call that started them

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
                old_info.control.cancel_for("superseded")  # first reason wins (a stop stays a stop)
            running.cancel()
            try:
                await running
            except asyncio.CancelledError:
                if asyncio.current_task() is not None and asyncio.current_task().cancelling():
                    raise
            except Exception:
                pass
            # The old turn writes its note into the thread in shielded clean-up: the new
            # turn starts only after that, so the two never write one thread together.
            await self._wait_cleanup(old_info, user_id, chat_id)
        run_id = uuid.uuid4().hex
        info = TurnInfo(
            run_id=run_id,
            user_id=user_id,
            chat_id=chat_id,
            kind=_kind_of(text, source),
            text=text,
            file_id=file_id,
            source=source,
        )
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
        self._register(info, task, record)
        return TurnHandle(run_id=run_id, task=task)

    def _register(self, info: TurnInfo, task: "asyncio.Task", record: Dict[str, Any]) -> None:
        """Put a started turn on the manager (no await: callers rely on it being atomic)."""
        manager = self.manager
        key = (info.user_id, info.chat_id)
        manager.turns[key] = task
        manager.turn_info[key] = info
        manager.run_tasks[info.run_id] = task
        timeout = _timeout_for(info.kind)
        if timeout > 0:
            info.timer = asyncio.get_running_loop().call_later(
                timeout, self._on_timeout, info, task
            )
        # A task cancelled before its first step never runs ``_run`` (so never its
        # ``finally``): the callback still releases the bookkeeping and saves the record.
        task.add_done_callback(lambda t, _i=info, _r=record: self._on_task_done(t, _i, _r))

    def _on_timeout(self, info: TurnInfo, task: "asyncio.Task") -> None:
        if task.done():
            return
        logger.warning("[%s:%s] Turn timed out; cancelling it", info.user_id, info.chat_id)
        info.control.cancel_for("timeout")
        task.cancel()

    async def cancel_turn(
        self, user_id: str, chat_id: str, reason: str = "stopped", *, wait: bool = False
    ) -> bool:
        """Cancel the chat's running turn (the user pressed stop). True when one was cancelled.

        Any socket of the user can stop a turn another socket started: it belongs to the
        ``(user, chat)``. A turn that is only waiting for an approval is closed instead
        (its commands rejected). Returns at once: the turn cleans up in the background and
        sends its ``cancelled`` status when it is done, so a socket's receive loop is never
        held up. ``wait`` (deleting a chat or user) waits for the clean-up, bounded.
        """
        key = (user_id, chat_id)
        task = self.manager.turns.get(key)
        info = self.manager.turn_info.get(key)
        if task is not None and not task.done():
            logger.info("[%s:%s] Cancelling the turn (%s)", user_id, chat_id, reason)
            if info is not None:
                info.control.cancel_for(reason)
            task.cancel()
            if wait:
                await self._settle(task, info, user_id, chat_id)
            return True
        if await self.approvals.load(user_id, chat_id) is None:
            return False
        closing = self.reject_pending(user_id, chat_id, STOP_REJECTION, "denied")
        if wait:
            return await closing
        self._spawn(closing)
        return True

    async def cancel_user_turns(self, user_id: str, reason: str, *, wait: bool = True) -> int:
        """Cancel every running turn of one user (the user is being deleted)."""
        count = 0
        for (uid, chat_id), task in list(self.manager.turns.items()):
            if uid == user_id and not task.done():
                if await self.cancel_turn(uid, chat_id, reason, wait=wait):
                    count += 1
        return count

    def _spawn(self, coro: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _settle(
        self, task: "asyncio.Task", info: Optional[TurnInfo], user_id: str, chat_id: str
    ) -> None:
        """Wait (bounded) for a cancelled turn and its clean-up."""
        await asyncio.wait({task}, timeout=CANCEL_SETTLE_SECONDS)
        await self._wait_cleanup(info, user_id, chat_id)

    async def _wait_cleanup(
        self, info: Optional[TurnInfo], user_id: str, chat_id: str
    ) -> None:
        """Wait for the shielded clean-up of a cancelled turn (its checkpoint write)."""
        if info is None:
            return
        pending = [t for t in info.control.cleanup if not t.done()]
        if not pending:
            return
        _done, still = await asyncio.wait(pending, timeout=CANCEL_SETTLE_SECONDS)
        if still:
            logger.warning(
                "[%s:%s] The cancelled turn's clean-up is still running after %.0fs",
                user_id,
                chat_id,
                CANCEL_SETTLE_SECONDS,
            )

    async def shutdown(self) -> int:
        """Cancel every running turn (server shutdown); each leaves its note. Returns how many."""
        tasks, infos = [], []
        for key, task in list(self.manager.turns.items()):
            if task.done():
                continue
            info = self.manager.turn_info.get(key)
            if info is not None:
                info.control.cancel_for("shutdown")
                infos.append(info)
            task.cancel()
            tasks.append(task)
        if tasks:
            await asyncio.wait(tasks, timeout=CANCEL_SETTLE_SECONDS)
            for info in infos:
                await self._wait_cleanup(info, info.user_id, info.chat_id)
        if self._background:
            await asyncio.wait(list(self._background), timeout=CANCEL_SETTLE_SECONDS)
        return len(tasks)

    def is_running(self, user_id: str, chat_id: str) -> bool:
        task = self.manager.turns.get((user_id, chat_id))
        return task is not None and not task.done()

    def _frame_lock(self, key: Tuple[str, str]) -> asyncio.Lock:
        """Orders a chat's last frame of a turn against the state a socket is told when
        it binds to the chat (see ``replay_state``)."""
        return self._frame_locks.setdefault(key, asyncio.Lock())

    def _is_working(self, key: Tuple[str, str]) -> bool:
        task = self.manager.turns.get(key)
        info = self.manager.turn_info.get(key)
        return task is not None and not task.done() and not (info is not None and info.ending)

    async def replay_state(
        self, user_id: str, chat_id: str, send: Callable[[str], Awaitable[None]]
    ) -> None:
        """Tell one socket what the chat is doing (open / switch / reconnect): ``running``
        while a turn is in progress, ``idle`` when none is (so the tab clears a stale
        "working"), then a pending approval as its request.

        The decision and the frame are one step under the chat's frame lock, and a turn
        takes the same lock to send its last frame: a turn that ended after the socket was
        bound has already delivered that frame to it, and ``idle`` follows; one that ends
        later sends its frame after ``running``. Either way the tab ends up idle.
        """
        key = (user_id, chat_id)
        async with self._frame_lock(key):
            if self._is_working(key):
                state, message = "running", "Working on it."
            else:
                state, message = "idle", "Nothing is running."
            await send(
                _frame(MessageType.status, StatusPayload(message=message, state=state), user_id, chat_id)
            )
        await self.replay_pending(user_id, chat_id, send)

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
        if info.timer is not None:
            info.timer.cancel()
        if manager.turns.get(key) is task:
            manager.turns.pop(key, None)
            manager.turn_info.pop(key, None)
        manager.run_tasks.pop(info.run_id, None)
        lock = self._frame_locks.get(key)
        if lock is not None and not lock.locked() and manager.turns.get(key) is None:
            self._frame_locks.pop(key, None)
        if task.cancelled() and not info.began and not info.resume:
            # Cancelled before ``_run`` took its first step: nothing of it ran, yet the
            # user's message is on screen. Record it (and end "working") like any cancel.
            cleanup = asyncio.get_running_loop().create_task(self._finish_unstarted(info))
            info.control.cleanup.append(cleanup)
        if not task.cancelled() and task.exception() is not None:
            logger.error(
                "[%s:%s] Turn task failed: %s", info.user_id, info.chat_id, task.exception()
            )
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
        info.began = True
        info.resume = resume is not None
        status, reply, error = "error", None, None
        bot: Any = None
        resume_started = False
        agent_called = False  # the bot's own turn (which keeps its trace) has begun
        self._touch(user_id)
        CURRENT_TURN.set(info.control)  # the provider reads the cancel reason from it

        async def send(frame: str) -> None:
            if deliver is not None:
                await deliver(frame, chat_id)
            else:
                await manager.send_to_chat(user_id, chat_id, frame)

        async def send_last(frame: str) -> None:
            """The turn's closing frame (reply, error, cancelled): after it the chat is no
            longer "working". Under the frame lock, see ``replay_state``."""
            async with self._frame_lock(key):
                info.ending = True
                await send(frame)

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
                    agent_called = True
                    if resume is not None:
                        resume_started = True
                        resume = self._reject_stale_actions(bot, claimed, resume)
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
                        async with self._frame_lock(key):
                            info.ending = True  # paused: the request, not "working", is shown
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
                await send_last(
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
                    await send_last(
                        _frame(
                            MessageType.error,
                            ErrorPayload(message=f"Error processing message: {error}"),
                            user_id,
                            chat_id,
                        )
                    )
                    reply = None
        except asyncio.CancelledError as cancelled:
            status = "cancelled"
            if resume is None and not agent_called and not info.control.leaves_no_trace:
                # Cancelled while the chat was getting ready (tools, naming): the agent has
                # not seen the message yet, so give its thread the message and a note.
                recorded = await self._record_unstarted(info, bot, cancelled)
                if not recorded and info.control.reason != "superseded":
                    try:
                        await asyncio.shield(
                            asyncio.wait_for(
                                send_last(
                                    _frame(
                                        MessageType.error,
                                        ErrorPayload(message=UNRECORDED_MESSAGE),
                                        user_id,
                                        chat_id,
                                    )
                                ),
                                5,
                            )
                        )
                    except BaseException:
                        pass  # best effort
            if info.control.reason != "superseded":
                # Tabs showing "typing" need a frame that ends the turn (`status` does).
                # Superseded turns send nothing: the new turn's frames take over.
                try:
                    await asyncio.shield(
                        asyncio.wait_for(
                            send_last(self._cancelled_frame(info)),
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
            if info.timer is not None:
                info.timer.cancel()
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

    @staticmethod
    def _cancelled_frame(info: TurnInfo) -> str:
        return _frame(
            MessageType.status,
            StatusPayload(message=_cancelled_text(info.control.reason), state="cancelled"),
            info.user_id,
            info.chat_id,
        )

    async def _record_unstarted(self, info: TurnInfo, bot: Any, exc: BaseException) -> bool:
        """Give the agent's thread the question of a turn that was cancelled before the
        agent's own turn began (and a note). Gets the chat's bot when the turn never had
        one. False when that was not possible. Bounded and shielded: a second cancel
        cannot cut it short."""
        done: List[bool] = []

        async def work() -> None:
            target = bot or await self._get_bot(info.user_id, info.chat_id)
            await target.record_unstarted_turn(
                info.text, exc, file_id=info.file_id, source=info.source
            )
            done.append(True)

        await shielded_cleanup(
            work(), timeout=CANCEL_SETTLE_SECONDS, what=f"unstarted turn {info.chat_id}"
        )
        return bool(done)

    async def _finish_unstarted(self, info: TurnInfo) -> None:
        """A turn cancelled before ``_run`` ran: record its question, send the cancelled
        status. Runs as a background task of the turn (a replacing turn waits for it)."""
        CURRENT_TURN.set(info.control)
        try:
            if not info.control.leaves_no_trace:
                recorded = await self._record_unstarted(info, None, asyncio.CancelledError())
                if not recorded and info.control.reason != "superseded":
                    await self.manager.send_to_chat(
                        info.user_id,
                        info.chat_id,
                        _frame(
                            MessageType.error,
                            ErrorPayload(message=UNRECORDED_MESSAGE),
                            info.user_id,
                            info.chat_id,
                        ),
                    )
            if info.control.reason != "superseded":
                await self.manager.send_to_chat(
                    info.user_id, info.chat_id, self._cancelled_frame(info)
                )
        except Exception as exc:  # pragma: no cover - best effort
            logger.warning("[%s:%s] Could not finish the cancelled turn: %s", info.user_id, info.chat_id, exc)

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
            "kind": info.kind,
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

    @staticmethod
    def _reject_stale_actions(
        bot: Any, claimed: Optional[Dict[str, Any]], decisions: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Turn an approval into a rejection when its tool no longer exists by that name.

        A request created before tools were renamed (``git_git_add``) must never be
        approved against whatever tool now carries that name or none: it is rejected.
        """
        actions = (claimed or {}).get("actions") or []
        loaded = getattr(bot, "_loaded_tools", False)
        if loaded is not None and not isinstance(loaded, (list, tuple)):
            return decisions  # not a real bot (nothing to check against)
        if len(actions) != len(decisions):
            return decisions
        from sparky.tool_names import live_tool_names

        live = live_tool_names(loaded)
        out = []
        for action, decision in zip(actions, decisions):
            name = action.get("name") if isinstance(action, dict) else None
            if decision.get("type") == "approve" and name not in live:
                decision = {
                    "type": "reject",
                    "message": f"The tool '{name}' no longer exists under that name "
                    "(tools were renamed). Nothing was run; ask again if still needed.",
                }
            out.append(decision)
        return out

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
        run_id = run["run_id"]
        info = TurnInfo(
            run_id=run_id,
            user_id=user_id,
            chat_id=chat_id,
            kind=claimed.get("kind") or _kind_of("", claimed.get("source")),
            resume=True,
        )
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
        self._register(info, task, run)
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
