"""The per-turn grounding record: were the identifiers a reply cited ever retrieved?

Written by the RUNTIME at the end of a live chat turn, never by the agent. It is a
mechanical string match and nothing else. From the assistant's final reply it extracts the
checkable identifiers of a few strict shapes (commit-like hashes, file paths with an
optional line, UUIDs, URLs) and says, for each one, where the model could have got it
from this turn:

``tool``     the identifier appears in a tool result or a tool call argument of this turn
``user``     it appears in the user's message of this turn
``earlier``  it appears in an earlier message of the same chat (user, assistant or tool)
``prompt``   it appears in the per-turn context block given to the model (memory notes,
             runtime lines). The fixed system prompt and the per-call status lines are
             NOT searched.
``none``     nowhere above: the "ungrounded" identifiers

First match wins, in that order. An identifier can be correct and still ungrounded (the
model may know it from training); and a grounded one may be misused. The record does not
judge the reasoning, only whether the cited facts were retrieved.

Dates, bare numbers, counts, version numbers and plain words are never extracted.
This module is pure (no database, no model); the store keeps the rows and the tool, the
API and the Brain read them through ``summarize``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

MAX_FINAL_CHARS = 200_000  # the reply text searched for identifiers
MAX_SOURCE_CHARS = 4_000_000  # each body of text searched (tool results, earlier chat, ...)
MAX_IDENTIFIERS = 60
MAX_IDENTIFIER_CHARS = 200
DEFAULT_MAX_ROWS = 2000
DEFAULT_DAYS = 7
MAX_DAYS = 90
RECENT_NONE_SHOWN = 10

CLASSES = ("tool", "user", "earlier", "prompt", "none")
KINDS = ("hex", "uuid", "path", "fileline", "url")

# Kinds of identifier the model-facing tool may print, and only in these shapes (see
# ``model_safe``): anything else is counted but never shown to the model.
MODEL_SHOWN_KINDS = ("hex", "uuid", "path", "fileline")

CODE_EXTENSIONS = frozenset(
    "py js ts tsx jsx md json yml yaml toml sql sh css html txt ini cfg".split()
)
# Product names that look like a file name (``Node.js``).
_NOT_FILES = frozenset({"node.js", "next.js", "vue.js", "d3.js", "three.js", "express.js",
                        "react.js", "nest.js", "nuxt.js", "chart.js", "p5.js"})

HEADER = (
    "Written by the runtime from string matching, not by you. It shows whether the "
    "identifiers you cited were retrieved in that turn; it does not show whether your "
    "reasoning about them was right. An identifier can be correct and still ungrounded."
)
EXPLANATION = (
    "Written by the runtime from string matching. It shows whether the commit hashes, file "
    "paths, ids and URLs in Sparky's replies were found in a tool result, your message, "
    "earlier in the chat or its context; not whether what it said about them was right."
)

# What the generated "My self-model" sheet says about the record (read from here).
SHEET_BULLET = (
    "`grounding_report(days=7)` is read-only and written by the runtime, not by me: for each live chat "
    "turn it matched the checkable identifiers in my final reply (commit-like hashes, file paths with an "
    "optional line, UUIDs, URLs; never dates, numbers or words) against the tool results and tool call "
    "arguments of that turn, the user's message, earlier messages of the chat and the per-turn context, and "
    "classed each as `tool`, `user`, `earlier`, `prompt` or `none` (first match wins). The report gives "
    "counts, the share of `none`, the same split for turns with and without tool calls (a turn resumed after "
    "an approval is only partly seen and is left out of the rates), and up to "
    f"{RECENT_NONE_SHOWN} recent `none` identifiers (hash, UUID and repo-relative path shapes only, "
    "paths only from chats that were clean (nothing outside read) up to and including that turn; never a sentence). It is string matching: an identifier can "
    "be correct and still ungrounded. It is local (counts and strict-shape strings written by code), "
    "kept at most `SPARKY_GROUNDING_MAX_ROWS` rows per user, and not offered to sub-agents or unattended runs."
)


def max_rows() -> int:
    """Rows kept per user (``SPARKY_GROUNDING_MAX_ROWS``, default 2000, at least 1)."""
    try:
        return max(1, int((os.getenv("SPARKY_GROUNDING_MAX_ROWS") or "").strip() or DEFAULT_MAX_ROWS))
    except ValueError:
        return DEFAULT_MAX_ROWS


def _bounded(text: Optional[str], limit: int) -> str:
    if not text or not isinstance(text, str):
        return ""
    return text if len(text) <= limit else text[:limit]


def clamp_days(days: Any) -> int:
    try:
        value = int(days)
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return min(max(value, 1), MAX_DAYS)


# -- extraction -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Identifier:
    text: str
    kind: str


_URL_RE = re.compile(r"https?://[^\s<>\"'`\\]+")
_URL_TRAIL = ".,;:!?)]}*_>"
_UUID_RE = re.compile(
    r"(?<![0-9A-Za-z_])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(?![0-9A-Za-z_])"
)
_PATH_RUN_RE = re.compile(r"[A-Za-z0-9_.@+~/-]+(?::(\d{1,6}))?")
_HEX_RE = re.compile(r"(?<![0-9A-Za-z_])[0-9a-f]{7,40}(?![0-9A-Za-z_])")
_HOST_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def _mask(text: str, spans: Iterable[Tuple[int, int]]) -> str:
    chars = list(text)
    for a, b in spans:
        for i in range(a, b):
            chars[i] = " "
    return "".join(chars)


_DIR_ROOTS = frozenset(
    "src app lib agent web_ui docs doc tests test packages scripts config internal cmd pkg bin "
    "public static components pages".split()
)


def _accept_path(token: str) -> bool:
    """Is this run of path characters a file path? Rules (all strict): at least one letter,
    not a flag; a known code/doc extension on the last segment (with or without a
    directory), or else a directory path: absolute / ``./`` / ``../`` / ``~/`` with at
    least two segments, three or more segments, or two segments with a trailing slash.
    ``and/or`` and ``input/output`` are not paths; neither are host names."""
    if not token or token.startswith("-") or not re.search(r"[A-Za-z]", token):
        return False
    has_sep = "/" in token
    segments = [s for s in token.split("/") if s]
    if not segments or all(set(s) <= {"."} for s in segments):
        return False
    if has_sep and _HOST_RE.match(segments[0]) and segments[0].rsplit(".", 1)[1].lower() not in CODE_EXTENSIONS:
        return False  # example.com/a/b: a URL without its scheme
    last = segments[-1]
    if "." in last.strip("."):
        stem, ext = last.rsplit(".", 1)
        if stem and ext in CODE_EXTENSIONS:
            return not (not has_sep and last.lower() in _NOT_FILES)
    if not has_sep:
        return False
    anchored = token.startswith(("/", "./", "../", "~/"))
    if anchored:
        return len(segments) >= 2
    if len(segments) >= 3:
        # ``read/write/execute`` and ``TCP/UDP/ICMP`` are lists of words, not directories:
        # an unanchored, extensionless run needs a typical directory name or a character
        # words do not have (digit, ``_``, ``-``, ``.``, ``@``).
        return segments[0].lower() in _DIR_ROOTS or any(re.search(r"[_.@0-9-]", seg) for seg in segments)
    return len(segments) == 2 and token.endswith("/")


def normalize_url(url: str) -> str:
    """Compare form of a URL: lower-case scheme and host, no fragment, no trailing slash,
    no default port."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = (parts.hostname or "").lower()
    port = parts.port if parts.port not in (None, 80, 443) else None
    netloc = f"{host}:{port}" if port else host
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{netloc}{path}{query}"


def extract_identifiers(text: Optional[str]) -> List[Identifier]:
    """Checkable identifiers of strict shapes in ``text``, in order of appearance, without
    duplicates, at most ``MAX_IDENTIFIERS`` of at most ``MAX_IDENTIFIER_CHARS`` characters."""
    if not text or not isinstance(text, str):
        return []
    found: List[Tuple[int, str, str]] = []
    spans: List[Tuple[int, int]] = []

    for m in _URL_RE.finditer(text):
        url = m.group(0)
        end = m.end()
        while url and url[-1] in _URL_TRAIL:
            url = url[:-1]
            end -= 1
        if re.match(r"https?://[^/\s?#]+", url) and len(url) > len("https://x"):
            found.append((m.start(), url, "url"))
        spans.append((m.start(), m.end()))
    masked = _mask(text, spans)

    spans = []
    for m in _UUID_RE.finditer(masked):
        found.append((m.start(), m.group(0), "uuid"))
        spans.append((m.start(), m.end()))
    masked = _mask(masked, spans)

    spans = []
    for m in _PATH_RUN_RE.finditer(masked):
        run = m.group(0)
        line = m.group(1)
        token = run[: len(run) - len(line) - 1] if line else run
        stripped = token.rstrip(".-")
        if line and stripped != token:
            line = None  # "x.py.:3" is not a reference
        token = stripped
        if _accept_path(token):
            ident = f"{token}:{line}" if line else token
            found.append((m.start(), ident, "fileline" if line else "path"))
            spans.append((m.start(), m.end()))
    masked = _mask(masked, spans)

    for m in _HEX_RE.finditer(masked):
        value = m.group(0)
        if re.search(r"[a-f]", value) and re.search(r"[0-9]", value):
            found.append((m.start(), value, "hex"))

    found.sort(key=lambda t: t[0])
    out: List[Identifier] = []
    seen = set()
    for _, ident, kind in found:
        if ident in seen or len(ident) > MAX_IDENTIFIER_CHARS:
            continue
        seen.add(ident)
        out.append(Identifier(ident, kind))
        if len(out) >= MAX_IDENTIFIERS:
            break
    return out


# -- classification -------------------------------------------------------------------------

def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _occurs(hay: str, needle: str, kind: str) -> bool:
    """``needle`` appears in ``hay`` verbatim (case-sensitive) at a token boundary. A hash
    may be a prefix of a longer hex string (a short hash of a full one is grounded)."""
    if not needle:
        return False
    start = 0
    while True:
        i = hay.find(needle, start)
        if i < 0:
            return False
        start = i + 1
        if i > 0:
            left = hay[i - 1]
            if _is_word(left) or (kind in ("path", "fileline") and left in ".-~"):
                continue
        j = i + len(needle)
        if j < len(hay):
            right = hay[j]
            if kind == "hex":
                if right.isalnum() and right.lower() not in "0123456789abcdef" or right == "_":
                    continue
            elif kind == "uuid":
                if _is_word(right) or right == "-":
                    continue
            elif _is_word(right):
                continue
        return True


def _path_variants(path: str, strip_prefixes: Sequence[str]) -> List[str]:
    out = [path]
    current = path
    for prefix in strip_prefixes:
        if prefix and current.startswith(prefix):
            current = current[len(prefix):]
            out.append(current)
    changed = True
    while changed:
        changed = False
        for lead in ("./", "../", "~/", "/"):
            if current.startswith(lead) and len(current) > len(lead):
                current = current[len(lead):]
                out.append(current)
                changed = True
    return list(dict.fromkeys(out))


class _Haystack:
    """One body of text to search, with its URLs normalised once."""

    def __init__(self, text: str):
        self.text = text or ""
        self._urls: Optional[set] = None

    def urls(self) -> set:
        if self._urls is None:
            found = set()
            for m in _URL_RE.finditer(self.text):
                url = m.group(0)
                while url and url[-1] in _URL_TRAIL:
                    url = url[:-1]
                found.add(normalize_url(url))
            self._urls = found
        return self._urls

    def contains(self, ident: Identifier, strip_prefixes: Sequence[str] = ()) -> bool:
        if not self.text:
            return False
        if ident.kind == "url":
            return normalize_url(ident.text) in self.urls()
        if ident.kind in ("path", "fileline"):
            path, line = ident.text, None
            if ident.kind == "fileline":
                path, line = ident.text.rsplit(":", 1)
            variants = _path_variants(path, strip_prefixes)
            if line is None:
                return any(_occurs(self.text, v, "path") for v in variants)
            if any(_occurs(self.text, f"{v}:{line}", "fileline") for v in variants):
                return True
            base = path.rsplit("/", 1)[-1]
            return (
                _occurs(self.text, f"{base}:{line}", "fileline")
                and any(_occurs(self.text, v, "path") for v in variants)
            )
        return _occurs(self.text, ident.text, ident.kind)


def classify(
    identifiers: Sequence[Identifier],
    *,
    tool_text: str = "",
    tool_args_text: str = "",
    user_text: str = "",
    earlier_text: str = "",
    prompt_text: Optional[str] = "",
    strip_prefixes: Sequence[str] = (),
) -> List[Dict[str, str]]:
    """``[{text, kind, class}]``, first matching class wins (tool, user, earlier, prompt,
    none). ``tool_text`` is the tool results; ``tool_args_text`` (call arguments) grounds
    file paths only."""
    results = _Haystack(tool_text)
    with_args = _Haystack(f"{tool_text}\n{tool_args_text}" if tool_args_text else tool_text)
    rest = [
        ("user", _Haystack(user_text)),
        ("earlier", _Haystack(earlier_text)),
        ("prompt", _Haystack(prompt_text or "")),
    ]
    out: List[Dict[str, str]] = []
    for ident in identifiers:
        label = "none"
        tool_hay = with_args if ident.kind in ("path", "fileline") else results
        for name, hay in [("tool", tool_hay)] + rest:
            if hay.contains(ident, strip_prefixes):
                label = name
                break
        out.append({"text": ident.text, "kind": ident.kind, "class": label})
    return out


# -- messages -------------------------------------------------------------------------------

def _get(message: Any, key: str) -> Any:
    value = getattr(message, key, None)
    if value is None and isinstance(message, dict):
        value = message.get(key)
    return value


def _is_tool_message(message: Any) -> bool:
    return type(message).__name__ == "ToolMessage" or _get(message, "role") == "tool" or (
        isinstance(message, dict) and message.get("type") == "tool"
    )


def _is_human(message: Any) -> bool:
    return type(message).__name__ == "HumanMessage" or _get(message, "role") in ("user", "human") or (
        isinstance(message, dict) and message.get("type") == "human"
    )


def _content_text(content: Any) -> str:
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
                if part.get("text"):
                    parts.append(str(part["text"]))
                elif part.get("type") in ("tool_use", "function_call", "tool_call") and part.get("input"):
                    parts.append(_dump(part.get("input")))
                elif isinstance(part.get("content"), (str, list)):
                    parts.append(_content_text(part.get("content")))
        return "\n".join(parts)
    return str(content)


def _dump(value: Any) -> str:
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except Exception:
        return str(value)


def _call_args_text(message: Any) -> str:
    parts: List[str] = []
    calls = _get(message, "tool_calls")
    if isinstance(calls, (list, tuple)):
        for call in calls:
            args = call.get("args") if isinstance(call, dict) else getattr(call, "args", None)
            if args:
                parts.append(_dump(args))
    extra = _get(message, "additional_kwargs")
    if isinstance(extra, dict) and isinstance(extra.get("tool_calls"), (list, tuple)):
        for call in extra["tool_calls"]:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict) and fn.get("arguments"):
                parts.append(str(fn["arguments"]))
    return "\n".join(parts)


def tool_results_of(turn_messages: Sequence[Any]) -> str:
    """Tool results of one turn (never the assistant's own words or its call arguments)."""
    return "\n".join(
        p for p in (_content_text(_get(m, "content")) for m in turn_messages or () if _is_tool_message(m)) if p
    )


def tool_args_of(turn_messages: Sequence[Any]) -> str:
    """Arguments of the tool calls of one turn. These are the model's OWN words: they only
    ground file paths (reading ``a/b.py`` retrieves it though the result never names it), never
    hashes, UUIDs or URLs (a hash it made up and passed to ``git show`` is not grounded)."""
    parts: List[str] = []
    for m in turn_messages or ():
        if _is_tool_message(m):
            continue
        args = _call_args_text(m)
        if args:
            parts.append(args)
        content = _get(m, "content")
        if isinstance(content, list):  # tool_use blocks carry their input in the content
            for part in content:
                if isinstance(part, dict) and part.get("type") in ("tool_use", "function_call", "tool_call"):
                    parts.append(_dump(part.get("input") or part.get("args") or ""))
    return "\n".join(p for p in parts if p)


def tool_text_of(turn_messages: Sequence[Any]) -> str:
    """Tool results and tool call arguments of one turn."""
    return "\n".join(p for p in (tool_results_of(turn_messages), tool_args_of(turn_messages)) if p)


def all_text_of(messages: Sequence[Any]) -> str:
    """Every message of ``messages`` (user, assistant, tool) with call arguments."""
    parts: List[str] = []
    for m in messages or ():
        parts.append(_content_text(_get(m, "content")))
        if not _is_tool_message(m):
            args = _call_args_text(m)
            if args:
                parts.append(args)
    return "\n".join(p for p in parts if p)


def earlier_messages(all_messages: Sequence[Any], turn_messages: Sequence[Any]) -> List[Any]:
    """The messages of the chat before this turn: everything up to the first message of the
    turn, less the user's message that started it."""
    messages = list(all_messages or ())
    ids = {getattr(m, "id", None) for m in turn_messages or ()} - {None}
    cut = len(messages)
    if ids:
        for i, m in enumerate(messages):
            if getattr(m, "id", None) in ids:
                cut = i
                break
    elif turn_messages:
        cut = max(len(messages) - len(turn_messages), 0)
    elif messages and _is_human(messages[-1]):
        cut = len(messages)
    if cut > 0 and _is_human(messages[cut - 1]):
        cut -= 1
    return messages[:cut]


def count_tool_calls(turn_messages: Sequence[Any]) -> int:
    from knowledge_graph.compiler import _tool_call_names

    calls = 0
    results = 0
    for m in turn_messages or ():
        if _is_tool_message(m):
            results += 1
            continue
        names = _tool_call_names(m)
        calls += len(names or [])
    return calls or results


def turn_is_local(turn_messages: Sequence[Any]) -> bool:
    """No tool outside ``CONVERSATION_SAFE_TOOLS`` ran in the turn (fails closed)."""
    from knowledge_graph.compiler import CONVERSATION_SAFE_TOOLS, _tool_call_names

    for m in turn_messages or ():
        if _is_tool_message(m):
            continue
        names = _tool_call_names(m)
        if names is None or any(n not in CONVERSATION_SAFE_TOOLS for n in names):
            return False
    return True


def build_record(
    *,
    final_text: Optional[str],
    turn_messages: Sequence[Any],
    user_text: Optional[str],
    earlier: Sequence[Any],
    prompt_text: Optional[str],
    strip_prefixes: Sequence[str] = (),
    clean_chat: bool = False,
    partial: bool = False,
) -> Dict[str, Any]:
    """The row's content: ``{tool_calls, local_turn, clean_chat, partial, identifiers, counts,
    items}``. ``clean_chat``: nothing outside ran in the chat up to and including this turn
    (decided by the caller, fail-closed); ``partial``: the turn's tool messages are incomplete
    (a resumed approval)."""
    idents = extract_identifiers(_bounded(final_text, MAX_FINAL_CHARS))
    items = classify(
        idents,
        tool_text=_bounded(tool_results_of(turn_messages), MAX_SOURCE_CHARS),
        tool_args_text=_bounded(tool_args_of(turn_messages), MAX_SOURCE_CHARS),
        user_text=_bounded(user_text or "", MAX_SOURCE_CHARS),
        earlier_text=_bounded(all_text_of(earlier), MAX_SOURCE_CHARS) if idents else "",
        prompt_text=_bounded(prompt_text or "", MAX_SOURCE_CHARS),
        strip_prefixes=strip_prefixes,
    )
    counts = {c: 0 for c in CLASSES}
    for item in items:
        counts[item["class"]] += 1
    return {
        "tool_calls": count_tool_calls(turn_messages),
        "local_turn": turn_is_local(turn_messages),
        "clean_chat": bool(clean_chat),
        "partial": bool(partial),
        "identifiers": len(items),
        "counts": counts,
        "items": items,
    }


async def _chat_is_clean(
    store: Any, thread_ids: Sequence[str], messages: Sequence[Any], turn_kind: str
) -> bool:
    """Was the chat clean up to and including this turn, by the same notion ``reflect`` uses:
    a live turn, no MCP-taint marker on the thread, and no tool outside
    ``CONVERSATION_SAFE_TOOLS`` (or tool result showing a finding) anywhere in ``messages``.
    Fails closed: no history, an unreadable marker or any error is NOT clean."""
    from knowledge_graph.compiler import _messages_all_local

    if turn_kind != "live" or not messages:
        return False
    try:
        check = getattr(store, "thread_tainted", None)
        if check is None:
            return False
        for tid in dict.fromkeys(str(t) for t in thread_ids if t):
            if await check(tid) is not False:
                return False
        return bool(_messages_all_local(messages))
    except Exception:
        return False


async def record_turn(
    store: Any,
    *,
    user_id: Optional[str],
    chat_id: Optional[str],
    turn_kind: str,
    final_text: Optional[str],
    turn_messages: Sequence[Any],
    user_text: Optional[str],
    prompt_text: Optional[str],
    load_history: Callable[[], Awaitable[Sequence[Any]]],
    strip_prefixes: Sequence[str] = (),
    thread_id: Optional[str] = None,
    partial: bool = False,
) -> bool:
    """Build and store one turn's row. Never raises (a failure is logged, by type only:
    the turn it follows is not affected). Returns whether a row was written. The matching
    runs in a worker thread (long transcripts must not stall the event loop)."""
    if not user_id or not chat_id:
        return False
    try:
        final_text = _bounded(final_text, MAX_FINAL_CHARS)
        idents = extract_identifiers(final_text)
        earlier: List[Any] = []
        clean = False
        if idents:  # an empty row needs no history
            history = list(await load_history() or [])
            earlier = earlier_messages(history, turn_messages)
            clean = bool(history) and await _chat_is_clean(
                store, [thread_id, chat_id], list(earlier) + list(turn_messages or ()), turn_kind
            )
        record = await asyncio.to_thread(
            build_record,
            final_text=final_text,
            turn_messages=turn_messages,
            user_text=user_text,
            earlier=earlier,
            prompt_text=prompt_text,
            strip_prefixes=strip_prefixes,
            clean_chat=clean,
            partial=partial,
        )
        # A resumed turn's pre-resume messages are in ``earlier`` together with its user message.
        turn_index = (sum(1 for m in earlier if _is_human(m)) + (0 if partial else 1)) if idents else 0
        await store.add_turn_grounding(
            user_id=str(user_id),
            chat_id=str(chat_id).split(":task:", 1)[0],
            turn_kind=turn_kind,
            turn_index=turn_index,
            record=record,
            keep_rows=max_rows(),
        )
        return True
    except Exception as e:
        logger.warning("Could not write the grounding record: %s", type(e).__name__, exc_info=True)
        return False


# -- reading --------------------------------------------------------------------------------

_SAFE_HEX = re.compile(r"[0-9a-f]{7,40}")
_SAFE_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SAFE_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@+/-]{0,79}(:\d{1,6})?")


def model_safe(item: Dict[str, Any]) -> bool:
    """Is this identifier of a shape that may be printed to the model at all? Lower-case
    hash, UUID and repo-relative path shapes with a conservative character set (no URLs, no
    spaces, no absolute or ``..`` paths, at most 80 characters; ``fullmatch`` so a trailing
    newline cannot pass). Whether a PATH may be shown also depends on its row
    (``summarize``): hashes and UUIDs spell no words and are shown from any turn, a path only
    from a chat that was clean through its turn."""
    kind, text = item.get("kind"), item.get("text")
    if not isinstance(text, str) or kind not in MODEL_SHOWN_KINDS:
        return False
    if kind == "hex":
        return bool(_SAFE_HEX.fullmatch(text))
    if kind == "uuid":
        return bool(_SAFE_UUID.fullmatch(text))
    return bool(_SAFE_PATH.fullmatch(text)) and ".." not in text and "//" not in text


def _rate(none: int, total: int) -> Optional[float]:
    return round(none / total, 4) if total else None


def _split(turns: int, identifiers: int, none: int) -> Dict[str, Any]:
    return {"turns": turns, "identifiers": identifiers, "none": none, "none_rate": _rate(none, identifiers)}


def summarize(
    agg: Optional[Dict[str, Any]],
    recent: Sequence[Dict[str, Any]],
    *,
    days: int,
    for_model: bool,
) -> Dict[str, Any]:
    """The report as data. ``agg`` is the store's aggregate over the window and ``recent`` its
    newest rows with at least one ``none`` identifier (``chat_id``, ``created_at``,
    ``clean_chat``, ``items``). ``for_model`` restricts the listed identifiers to
    ``model_safe`` shapes (paths only from rows whose ``clean_chat`` is true; a hash or
    UUID, which can spell no words, from any turn)."""
    agg = agg or {}
    g = lambda k: int(agg.get(k) or 0)  # noqa: E731
    classes = {c: g(f"n_{c}") for c in CLASSES}
    total = g("identifiers")
    labels: Dict[str, str] = {}
    listed: List[Dict[str, Any]] = []
    withheld = 0
    for row in recent:
        stamp = row.get("created_at")
        date = stamp.strftime("%Y-%m-%d") if isinstance(stamp, datetime) else str(stamp or "")[:10]
        chat = str(row.get("chat_id") or "")
        for item in row.get("items") or ():
            if not isinstance(item, dict) or item.get("class") != "none":
                continue
            if for_model and not (
                model_safe(item) and (row.get("clean_chat") is True or item.get("kind") in ("hex", "uuid"))
            ):
                withheld += 1
                continue
            if len(listed) >= RECENT_NONE_SHOWN:
                continue
            label = labels.setdefault(chat, f"chat {len(labels) + 1}")
            entry = {"text": str(item.get("text")), "kind": str(item.get("kind")), "date": date, "chat": label}
            listed.append(entry)
    return {
        "days": days,
        "turns": g("turns"),
        "turns_with_identifiers": g("turns_with_identifiers"),
        "identifiers": total,
        "classes": classes,
        "none_rate": _rate(classes["none"], total),
        "without_tool_calls": _split(g("turns_no_tools"), g("ids_no_tools"), g("none_no_tools")),
        "with_tool_calls": _split(g("turns_tools"), g("ids_tools"), g("none_tools")),
        "recent_none": listed,
        "withheld_none": withheld if for_model else 0,
        "partial_turns": g("partial_turns"),
    }


def _pct(rate: Optional[float]) -> str:
    return "n/a" if rate is None else f"{round(rate * 100)}%"


def report_text(summary: Dict[str, Any]) -> str:
    """The tool's output: the fixed header, counts, and the listed identifiers (each one a
    strict-shape string written by code; never a sentence)."""
    c = summary["classes"]
    a, b = summary["without_tool_calls"], summary["with_tool_calls"]
    lines = [
        HEADER,
        "",
        f"Last {summary['days']} days: {summary['turns']} turns recorded, "
        f"{summary['turns_with_identifiers']} with at least one identifier.",
        f"Identifiers: {summary['identifiers']} (tool {c['tool']}, user {c['user']}, earlier {c['earlier']}, "
        f"prompt {c['prompt']}, none {c['none']}); share with none: {_pct(summary['none_rate'])}.",
        f"Turns without tool calls: {a['turns']} turns, {a['identifiers']} identifiers, {a['none']} none "
        f"({_pct(a['none_rate'])}).",
        f"Turns with tool calls: {b['turns']} turns, {b['identifiers']} identifiers, {b['none']} none "
        f"({_pct(b['none_rate'])}).",
    ]
    if summary.get("partial_turns"):
        lines.append(
            f"{summary['partial_turns']} turns resumed after an approval are only partly seen and are not in these counts."
        )
    listed = summary["recent_none"]
    if listed:
        lines += ["", "Recent identifiers found nowhere (newest first):"]
        lines += [f"- {e['date']}, {e['chat']}: {e['text']}" for e in listed]
    elif c["none"]:
        lines += ["", "No identifier of a shape that may be shown here is among the recent ones."]
    if summary.get("withheld_none"):
        lines.append(
            f"({summary['withheld_none']} more not listed: URLs, absolute paths, other shapes, or from chats "
            "that read outside content. They are in the counts.)"
        )
    return "\n".join(lines)
