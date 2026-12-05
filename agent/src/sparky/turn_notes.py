"""Notes the agent keeps about turns that did not complete.

A turn that is cancelled (stop, a newer message, shutdown, timeout) or fails leaves the
user's message in the thread, drops the turn's partial AI/tool messages (a tool call
without a result is rejected by the model providers) and appends one short assistant
message in a fixed bracketed form, so the agent can tell the user what happened:

    [This turn was cancelled before I replied: the user sent a new message.]

The note is for the agent's memory only. It exists in the LangGraph checkpoint, never as a
stored chat message and never as a ``message`` frame; the knowledge-graph compiler skips it.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextvars import ContextVar
from typing import Any, Awaitable, List, Optional

logger = logging.getLogger(__name__)

NOTE_MARKER = "sparky_turn_note"  # key in ``additional_kwargs`` of every note
SIGNATURE_KEY = "sparky_failure_sig"  # error signature of a failure note (see ``failure_signature``)

# Why a turn was cancelled (``TurnControl.reason``) -> the clause the note ends with.
CANCEL_REASONS = {
    "superseded": "the user sent a new message",
    "stopped": "the user pressed stop",
    "shutdown": "the server was shutting down",
    "timeout": "it ran longer than the time limit",
    "chat_deleted": "the chat was deleted",
}
# The thread is going away: the turn leaves nothing in it (no note, no message).
NO_TRACE_REASONS = frozenset({"chat_deleted"})
DEFAULT_CANCEL_REASON = "no reason was recorded"
RESTART_NOTE = "[This turn was interrupted by a server restart before I replied.]"

MAX_REASON_CHARS = 160


class TurnControl:
    """Mutable record shared by a running turn and the provider underneath it.

    The turn runner sets ``reason`` right before it cancels the turn's task; the provider
    reads it while it cleans the thread up (a ``CancelledError`` does not reliably carry it).
    """

    def __init__(self) -> None:
        self.reason: Optional[str] = None
        # Shielded clean-up tasks of the turn (checkpoint writes); whoever replaces the
        # turn waits for them so two turns never write one thread at the same time.
        self.cleanup: List["asyncio.Future[Any]"] = []

    def cancel_for(self, reason: str) -> None:
        """Record why the turn is cancelled. The first reason wins: a stop must not be
        relabelled as a timeout or a supersede by whatever cancels the turn next."""
        if self.reason is None:
            self.reason = reason

    @property
    def leaves_no_trace(self) -> bool:
        return self.reason in NO_TRACE_REASONS


# Who is talking in the turn in progress when it is not the account owner (the chat's
# speaker when the turn began, None = the owner). Stamped on the turn's human message so
# the knowledge compiler attributes each turn on its own, whatever the chat says later.
CURRENT_SPEAKER: ContextVar[Optional[str]] = ContextVar("sparky_current_speaker", default=None)
SPEAKER_KEY = "sparky_speaker"  # key in ``additional_kwargs`` of a speaker-stamped human message


def human_message(content: str) -> Any:
    """A human message, stamped with the turn's non-owner speaker when there is one."""
    from langchain_core.messages import HumanMessage

    speaker = CURRENT_SPEAKER.get()
    extra = {"additional_kwargs": {SPEAKER_KEY: speaker}} if speaker else {}
    return HumanMessage(content=content, **extra)


CURRENT_TURN: ContextVar[Optional[TurnControl]] = ContextVar(
    "sparky_current_turn", default=None
)


def _ran_tools_clause(ran_tools: bool) -> str:
    return " after running some tools and" if ran_tools else ""


def cancel_note(reason: Optional[str], ran_tools: bool = False) -> str:
    clause = CANCEL_REASONS.get(reason or "", DEFAULT_CANCEL_REASON)
    if ran_tools:
        return (
            "[This turn was cancelled after running some tools and before I replied: "
            f"{clause}. The completed tool calls above did happen.]"
        )
    return f"[This turn was cancelled before I replied: {clause}.]"


def restart_note(ran_tools: bool = False) -> str:
    if ran_tools:
        return (
            "[This turn was interrupted by a server restart after running some tools and "
            "before I replied. The completed tool calls above did happen.]"
        )
    return RESTART_NOTE


_SECRET_PATTERNS = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [redacted]"),
    (re.compile(r"\b(sk|pk|rk|xox[a-z]?|ghp|gho|ghs|glpat|AKIA)[-_A-Za-z0-9]{12,}"), "[redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]+"), "[redacted]"),
    (
        re.compile(
            r"(?i)\b([\w-]*(?:key|token|secret|password|passwd|pwd|authorization)[\w-]*)"
            r"(\s*[=:]\s*)[^\s,;&'\"]+"
        ),
        r"\1\2[redacted]",
    ),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@"), r"\1[redacted]@"),
    (re.compile(r"(?i)([?&](?:[\w-]*(?:key|token|secret|password|sig)[\w-]*)=)[^\s&]+"), r"\1[redacted]"),
    (re.compile(r"\b[A-Za-z0-9+/_-]{40,}={0,2}"), "[redacted]"),
]


def safe_reason(exc: BaseException) -> str:
    """One line describing ``exc`` without a traceback, paths-as-lines or secrets."""
    text = str(exc) or ""
    text = " ".join(text.split())  # one line
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    text = text.replace("[", "(").replace("]", ")")  # keep the note's brackets unambiguous
    if len(text) > MAX_REASON_CHARS:
        text = text[: MAX_REASON_CHARS - 3].rstrip() + "..."
    name = type(exc).__name__
    text = text.rstrip(". ")
    return f"{name}: {text}" if text else name


def error_note(exc: BaseException, ran_tools: bool = False) -> str:
    if ran_tools:
        return (
            "[This turn failed with an error after running some tools and before I replied: "
            f"{safe_reason(exc)}. The completed tool calls above did happen.]"
        )
    return f"[This turn failed with an error before I replied: {safe_reason(exc)}.]"


def unprocessed_note(exc: BaseException) -> str:
    """Note for a message the model could not take (it was removed from the thread)."""
    return (
        "[The user's previous message could not be processed and was not kept: "
        f"{safe_reason(exc)}.]"
    )


# -- failure classification ------------------------------------------------------------

_INPUT_STATUS = {400, 413, 414, 415, 422}
_INPUT_CLASS_NAMES = {
    # langchain_core: keyed to the request being invalid / too large / refused
    "ContextOverflowError",
    "ModelInvalidRequestError",
    "ModelRefusalError",
    # anthropic / openai / google SDKs
    "BadRequestError",
    "UnprocessableEntityError",
    "RequestTooLargeError",
    "ContentTooLargeError",
    "RequestBodyTooLargeAfterDecodingError",
    "PayloadTooLargeError",
    "InvalidArgument",
    "ContentFilterFinishReasonError",
}
_KEEP_CLASS_NAMES = {
    "ModelRateLimitError",
    "ModelTimeoutError",
    "ModelConnectionError",
    "ModelAPIError",
    "ModelAuthenticationError",
    "ModelPermissionDeniedError",
    "ModelNotFoundError",
    "RateLimitError",
    "APIConnectionError",
    "APITimeoutError",
    "InternalServerError",
    "OverloadedError",
    "ServiceUnavailableError",
    "GatewayTimeoutError",
    "ToolException",
    "GraphRecursionError",
    "ResourceExhausted",
    "ServiceUnavailable",
    "DeadlineExceeded",
    "TransportError",
    "TimeoutException",
    "ConnectError",
    "ReadError",
    "RemoteProtocolError",
}
_TRANSIENT_TYPES = (TimeoutError, ConnectionError, OSError)
# An invalid-looking request that is not about the message (billing, keys, quotas, the
# thread's own tool bookkeeping): removing the message would not help.
_NOT_INPUT_RE = re.compile(
    r"(?i)credit balance|billing|api[_ ]?key|quota|rate[_ ]?limit|overloaded|permission|"
    r"not[_ ]found|tool_use|tool_result|tool_call|must alternate|roles must"
)
_INPUT_TEXT_RE = re.compile(
    r"(?i)context[_ ]length|context window|maximum context|too many tokens|prompt is too long|"
    r"input is too long|request too large|payload too large|content[_ ]policy|content_filter|"
    r"blocked by (?:the )?safety|invalid[_ ]image|invalid (?:base64|attachment|file)|"
    r"unsupported (?:image|mime|media)|image .{0,40}(?:too large|invalid|corrupt)"
)


def _status_of(exc: BaseException) -> Optional[int]:
    for source in (exc, getattr(exc, "response", None)):
        for attr in ("status_code", "code", "http_status"):
            value = getattr(source, attr, None) if source is not None else None
            if isinstance(value, int) and not isinstance(value, bool) and 100 <= int(value) < 600:
                return int(value)
    return None


def _chain(exc: BaseException) -> List[BaseException]:
    out: List[BaseException] = []
    seen = set()
    while exc is not None and id(exc) not in seen and len(out) < 6:
        out.append(exc)
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__  # type: ignore[assignment]
    return out


def is_input_caused(exc: BaseException) -> bool:
    """True when ``exc`` was caused by the user's message itself (the provider rejects it:
    400/413/422, context too long, content policy, an unusable image or attachment), so the
    same message would fail again on every later turn. Timeouts, 5xx, rate limits, network
    and tool errors are not: the message is fine and a retry can work."""
    for err in _chain(exc):
        names = {c.__name__ for c in type(err).__mro__}
        if names & _KEEP_CLASS_NAMES and not names & _INPUT_CLASS_NAMES:
            return False
        if isinstance(err, _TRANSIENT_TYPES) and _status_of(err) is None:
            return False
        status = _status_of(err)
        text = str(err)
        if status is not None:
            if status in _INPUT_STATUS:
                return not (status == 400 and _NOT_INPUT_RE.search(text) and not _INPUT_TEXT_RE.search(text))
            return False  # 401/403/404/408/409/429/5xx: not the message
        if names & _INPUT_CLASS_NAMES:
            return not _NOT_INPUT_RE.search(text) or bool(_INPUT_TEXT_RE.search(text))
        if _INPUT_TEXT_RE.search(text):
            return True
    return False


def failure_signature(exc: BaseException) -> str:
    """A short stable key for "the same error again": exception type, status and the
    message with numbers, ids and quoted values removed."""
    status = _status_of(exc)
    text = " ".join(str(exc).split())[:200].lower()
    text = re.sub(r"[0-9a-f]{8,}|\d+", "#", text)
    text = re.sub(r"'[^']*'|\"[^\"]*\"", "?", text)
    return f"{type(exc).__name__}|{status or ''}|{text[:80]}"


async def shielded_cleanup(coro: Awaitable[Any], *, timeout: float, what: str) -> None:
    """Run checkpoint clean-up so that neither a second cancel nor a slow database cuts
    it short or lets it run on unseen: it runs as its own task (registered on the current
    turn, so a replacing turn waits for it), and the caller waits for it for at most
    ``timeout`` seconds, also when it is cancelled again meanwhile. Never raises."""
    task = asyncio.ensure_future(coro)
    control = CURRENT_TURN.get()
    if control is not None:
        control.cleanup.append(task)
    deadline = asyncio.get_running_loop().time() + timeout
    while not task.done():
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            logger.warning("Clean-up of %s still running after %.0fs; not waiting longer", what, timeout)
            return
        try:
            await asyncio.wait({task}, timeout=remaining)
        except asyncio.CancelledError:
            continue  # cancelled again: the clean-up goes on, we keep waiting for it
    if not task.cancelled() and task.exception() is not None:
        logger.warning("Clean-up of %s failed: %s", what, task.exception())


def is_turn_note(message: Any) -> bool:
    """True for a note written by this module (message object or dict)."""
    kwargs = getattr(message, "additional_kwargs", None)
    if kwargs is None and isinstance(message, dict):
        kwargs = message.get("additional_kwargs")
    return isinstance(kwargs, dict) and bool(kwargs.get(NOTE_MARKER))
