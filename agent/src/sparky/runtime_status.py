"""The "Your status" lines of the per-model-call system prompt.

Facts the code knows about the turn in progress that Sparky otherwise learns only
when a tool refuses: the turn kind, whether learning is on, whether this chat or turn
has read outside content, what is left of his self-model allowances.

Read-only. Every value comes from the source the gates use (the compiler's own
locality functions over the messages of this model call, the same store calls, the
same per-turn counters), never a re-implementation. The text lives only in the model
request (see ``TurnContextMiddleware``): it is not part of the graph state, so it is
never checkpointed, summarised, remembered, or counted as outside content. A fact
that cannot be determined is left out; nothing is guessed. Tool NAMES only, never
arguments or results; nothing from the safety screen.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

KIND_LIVE = "live chat"
KIND_UNATTENDED = "unattended run"
KIND_RESEARCH = "research turn"
KIND_SUBAGENT = "sub-agent"
# A live chat that may not change the self-model (MCP-sourced or flagged).
KIND_RESTRICTED = "live chat (MCP-sourced or flagged: no self-model changes)"

STATUS_HEADER = "## Your status this turn (computed by the code just now; not remembered)"

# Fixed wording of what each self-model action needs; matches the gates in
# ``knowledge_graph.compiler`` (``_self_turn_checks``, ``retire_self``,
# ``check_self_removal``).
GATES_SENTENCE = (
    "Recording a view with reflect needs learning on and a turn that has read nothing "
    "from outside (if the chat read outside content earlier, the view stays pending); "
    "retiring a view needs a chat that has read nothing from outside; forgetting a "
    "lesson or fact the owner told you needs only a turn that has read nothing from "
    "outside."
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9._:/@+\-]{1,80}")
_DB_TIMEOUT = 3.0


def _token(value: Any) -> Optional[str]:
    """A model id or tool name that is safe to put in the prompt, else None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _TOKEN_RE.fullmatch(value) else None


def last_reply_model(messages: Sequence[Any], label: Optional[str]) -> Optional[str]:
    """The model id the provider reported for the LAST AI message of the thread
    (``response_metadata`` ``model_name`` or ``model``) when it differs from the
    configured label's alias (the part after ``provider:``). None when absent."""
    from knowledge_graph.compiler import _is_skipped_message, _message_role

    last = None
    for m in reversed(list(messages)):
        if _message_role(m) == "ai" and not _is_skipped_message(m):
            last = m
            break
    if last is None:
        return None
    meta = getattr(last, "response_metadata", None)
    if meta is None and isinstance(last, dict):
        meta = last.get("response_metadata")
    if not isinstance(meta, dict):
        return None
    resolved = _token(meta.get("model_name")) or _token(meta.get("model"))
    if not resolved:
        return None
    label = (label or "").strip()
    alias = label.split(":", 1)[1] if ":" in label else label
    if resolved in (label, alias):
        return None
    return resolved


class TurnStatus:
    """Per-turn source of the status lines. Built by the orchestrator once per turn
    and read by the middleware before each model call. Never raises."""

    def __init__(
        self,
        *,
        kind: str,
        model: Optional[str] = None,
        user_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        store_getter: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.kind = kind
        self.model = model
        self.user_id = user_id
        self.thread_id = thread_id
        self._store_getter = store_getter
        # Cached for the turn (a DB read each): the learning flag, and the number of
        # views recorded in the last 24 hours when the turn began.
        self._learning: Optional[bool] = None
        self._daily_base: Optional[int] = None

    def _store(self) -> Any:
        return self._store_getter() if self._store_getter else None

    async def _learning_on(self) -> Optional[bool]:
        if self._learning is not None:
            return self._learning
        store, thread = self._store(), self.thread_id
        check = getattr(store, "chat_learning_enabled", None)
        if check is None or not thread:
            return None
        try:
            self._learning = bool(await asyncio.wait_for(check(thread), _DB_TIMEOUT))
        except Exception:
            logger.debug("status: could not read the learning flag", exc_info=True)
            return None
        return self._learning

    async def _daily_left(self, counter: Optional[Dict[str, int]]) -> Optional[int]:
        from knowledge_graph.compiler import MAX_NEW_REFLECTIONS_PER_DAY

        if self._daily_base is None:
            store = self._store()
            count = getattr(store, "count_recent_reflections", None)
            if count is None or not self.user_id:
                return None
            try:
                self._daily_base = int(
                    await asyncio.wait_for(count(self.user_id, 24), _DB_TIMEOUT)
                )
            except Exception:
                logger.debug("status: could not count recent views", exc_info=True)
                return None
        made = int((counter or {}).get("new", 0))
        return max(0, MAX_NEW_REFLECTIONS_PER_DAY - self._daily_base - made)

    async def render(self, messages: Sequence[Any]) -> str:
        """The status block for one model call over ``messages`` ("" when there is
        none: a sub-agent, or nothing is known)."""
        try:
            return await self._render(list(messages))
        except Exception:
            logger.debug("status: could not build the status block", exc_info=True)
            return ""

    async def _render(self, messages: List[Any]) -> str:
        if self.kind == KIND_SUBAGENT:
            return ""
        lines = [STATUS_HEADER]
        model = _token(self.model)
        parts = [f"Model: {model}"] if model else []
        if self.kind == KIND_LIVE:
            last = last_reply_model(messages, self.model)
            if last:
                parts.append(f"last reply generated by: {last}")
        if parts:
            lines.append("- " + "; ".join(parts))
        lines.append(f"- Turn kind: {self.kind}")
        if self.kind != KIND_LIVE:
            return "\n".join(lines)

        learning = await self._learning_on()
        if learning is not None:
            lines[-1] += f"; learning for this chat: {'on' if learning else 'off'}"

        from knowledge_graph.compiler import (
            _messages_all_local,
            current_turn_messages,
            first_outside_tool,
            turn_so_far_is_local,
        )

        chat_part = turn_part = None
        if _messages_all_local(messages):
            chat_part = "this chat has read outside content: no"
        else:
            name = _token(first_outside_tool(messages))
            chat_part = "this chat has read outside content: yes" + (
                f" (first: {name})" if name else ""
            )
        if turn_so_far_is_local(messages):
            turn_part = "this turn so far: local only"
        else:
            name = _token(first_outside_tool(current_turn_messages(messages)))
            turn_part = (
                f"this turn so far: read outside content ({name})"
                if name
                else "this turn so far: read outside content"
            )
        lines.append(f"- {chat_part}; {turn_part}")

        from knowledge_graph.recall import CURRENT_REFLECTIONS, MAX_REFLECTIONS_PER_TURN
        from knowledge_graph.compiler import MAX_NEW_REFLECTIONS_PER_DAY

        # Limits are shown only once reached, as limits and not as balances: a
        # visible quota invites spending it, and the conditions for recording a
        # view live in the refusal texts, where they explain a failure.
        counter = CURRENT_REFLECTIONS.get()
        allow: List[str] = []
        left = await self._daily_left(counter)
        if left == 0:
            allow.append("recording new views of your own: today's limit is reached")
        if counter is not None:
            removals = max(0, MAX_REFLECTIONS_PER_TURN - int(counter.get("retired", 0)))
            if removals == 0:
                allow.append("self removals: this turn's limit is reached")
        if allow:
            joined = "; ".join(allow)
            lines.append("- " + joined[0].upper() + joined[1:])
        return "\n".join(lines)


# The status source of the turn in progress, set by the orchestrator around each
# provider turn (None outside one: no block).
CURRENT_TURN_STATUS: contextvars.ContextVar[Optional[TurnStatus]] = contextvars.ContextVar(
    "sparky_turn_status", default=None
)
