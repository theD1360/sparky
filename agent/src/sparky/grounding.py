"""The per-turn grounding record: were the identifiers a reply cited ever retrieved?

Written by the RUNTIME at the end of a live chat turn, never by the agent. It is a
mechanical string match and nothing else. From the assistant's final reply it extracts the
checkable identifiers of a few strict shapes (commit-like hashes, file paths with an
optional line, UUIDs, URLs) and says, for each one, where the model could have got it
from this turn:

``tool_read``    the identifier appears in what a READING tool returned this turn (``read_file``,
                 ``get_knowledge_node``); for a file path or ``path:line``, that file was the
                 target of a ``read_file`` call (and the read covered the line, when the call
                 gave an offset or limit)
``tool_search`` it appears only in search or listing output (``grep``, ``glob``, ``ls``,
                 ``search_knowledge``, ``list_self_model``) or the arguments of such a call:
                 seen, but its content was not read in this turn
``tool_other``  it appears only in the result of any other tool (MCP, web fetch, sub-agent,
                 shell) or call arguments, so nothing is silently called "read"
                 (read beats search beats other)
``user``     it appears in the user's message of this turn
``earlier``  it appears in an earlier message of the same chat (user, assistant or tool)
``prompt``   it appears in the per-turn context block given to the model (memory notes,
             runtime lines). The fixed system prompt and the per-call status lines are
             NOT searched.
``none``     nowhere above: the "ungrounded" identifiers

First match wins, in that order (the three ``tool_*`` classes sum to the old ``tool``). An identifier can be correct and still ungrounded (the
model may know it from training); and a grounded one may be misused. The record does not
judge the reasoning, only whether the cited facts were retrieved.

Dates, bare numbers, counts, version numbers and plain words are never extracted.
This module is pure (no database, no model); the store keeps the rows and the tool, the
API and the Brain read them through ``summarize``.
"""

from __future__ import annotations

import asyncio
import bisect
import functools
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
RECENT_TURNS_SHOWN = 5  # turns listed one by one in the report
TURN_IDENTIFIERS_SHOWN = 8  # none / search only identifiers named per listed turn

TOOL_CLASSES = ("tool_read", "tool_search", "tool_other")
CLASSES = TOOL_CLASSES + ("user", "earlier", "prompt", "none")
# Rows written before the split carry the single class ``tool``; it stays valid for old rows.
LEGACY_TOOL_CLASS = "tool"

# Tool names by what they give the model. The orchestrator sees the stock Deep Agents tools and
# Sparky's in-process memory tools under their bare names (``sparky.tool_names``: they are never
# renamed; an MCP tool that collides is exposed as ``<server>_<tool>`` and so is "other").
READ_TOOLS = frozenset({"read_file", "get_knowledge_node"})
SEARCH_TOOLS = frozenset({"grep", "glob", "ls", "search_knowledge", "list_self_model"})
READ_FILE_TOOL = "read_file"
_PATH_ARG_KEYS = ("file_path", "path", "filename")
KINDS = ("hex", "uuid", "path", "fileline", "url", "line", "symbol")

# Kinds of identifier the model-facing tool may print, and only in these shapes (see
# ``model_safe``): anything else is counted but never shown to the model.
MODEL_SHOWN_KINDS = ("hex", "uuid", "path", "fileline", "line", "symbol")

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
    "optional line, UUIDs, URLs, lines given in prose such as `line 449` when a path can be bound to them, and code names in backticks or before a parenthesis such as `read_window` or `READ_LIMIT`; never dates, numbers or other words) against the tool results and tool call "
    "arguments of that turn, the user's message, earlier messages of the chat and the per-turn context, and "
    "classed each as `tool`, `user`, `earlier`, `prompt` or `none` (first match wins); `tool` is split into read (`read_file`, `get_knowledge_node`; for a path the file must be the target of a `read_file` call and, with an offset or limit, the read must cover the line), search only (`grep`, `glob`, `ls`, `search_knowledge`, `list_self_model`: seen in a listing, content not read) and other tool. The report gives "
    "counts for all chats and again without delegate chats, the share of `none`, the same split for turns with and without tool calls (a turn resumed after "
    "an approval is only partly seen and is left out of the rates), and up to "
    f"{RECENT_NONE_SHOWN} recent `none` identifiers (hash, UUID and repo-relative path shapes only, "
    "paths, lines and code names only from chats that were clean (nothing outside read) up to and including that turn; never a sentence), then the "
    f"{RECENT_TURNS_SHOWN} most recent turns with identifiers one by one (time, counts per class, and the `none` and search only ones by the same shape rules). A `read` class means the content was opened in that turn, not that the description of it is correct. It is string matching: an identifier can "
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


# A line given as prose: "line 449", "lines 360-490", "around line 1085", "~line 12" (the
# qualifiers are optional and change nothing: no tolerance is given for "around").
_PROSE_LINE_RE = re.compile(
    r"(?<![A-Za-z0-9_])lines?\s+~?(\d{1,6})(?:\s*(?:-|\u2013|to)\s*~?(\d{1,6}))?(?![0-9A-Za-z_])",
    re.I,
)
_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.S)
_SPAN_RE = re.compile(r"(?<!`)`([^`\n]{1,120})`(?!`)")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CALL_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\(")
SYMBOL_MIN, SYMBOL_MAX = 4, 80
# Prose words that pass the code-name shapes (CamelCase product names, ALL CAPS markers).
_SYMBOL_STOPLIST = frozenset(
    "todo note none true false null nan warning error info debug fixme hack important "
    "github gitlab javascript typescript postgresql openai youtube linkedin devops macos "
    "wordpress mongodb graphql sqlite iphone ipad airpods oauth".split()
)


def _is_symbol(token: str) -> bool:
    """Does this token look like a code name: an underscore, or ALL CAPS of 4+ characters, or a
    camelCase / PascalCase word with an internal capital; 4 to 80 characters, starting with a letter
    or underscore, not a hash and not a stop word."""
    if not (SYMBOL_MIN <= len(token) <= SYMBOL_MAX) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
        return False
    if token.lower() in _SYMBOL_STOPLIST or not re.search(r"[A-Za-z]", token) or not token.strip("_"):
        return False
    if re.fullmatch(r"[0-9a-f]{7,40}", token):
        return False
    if "_" in token:
        return True
    if token.isupper():
        return True  # ALL CAPS, 4 or more characters
    return bool(re.search(r"[A-Z]", token[1:])) and bool(re.search(r"[a-z]", token))


def _symbols_in(masked: str) -> List[Tuple[int, str]]:
    """``(position, token)`` of the code names in ``masked`` (URLs, UUIDs and paths blanked):
    a token inside an inline backtick span without spaces, or followed by ``(``. Fenced code
    blocks are left out."""
    text = _mask(masked, [m.span() for m in _FENCE_RE.finditer(masked)])
    found: List[Tuple[int, str]] = []
    for m in _SPAN_RE.finditer(text):
        body = m.group(1)
        if body != body.strip() or re.search(r"\s", body):
            continue
        for w in _WORD_RE.finditer(body):
            if _is_symbol(w.group(0)):
                found.append((m.start(1) + w.start(), w.group(0)))
    for m in _CALL_RE.finditer(text):
        if _is_symbol(m.group(1)):
            found.append((m.start(1), m.group(1)))
    return sorted(set(found))


PROSE_LINE_REACH = 160  # characters a path may sit before the "line N" it is bound to
_SENTENCE_END_RE = re.compile(r"[.!?](?:\s|$)|\n\s*\n")


_QUOTE_RES = (re.compile(r'"[^"\n]*"'), re.compile("\u201c[^\u201d\n]*\u201d"), re.compile(r"(?<!`)`[^`\n]+`(?!`)"))


def _quoted_spans(text: str) -> List[Tuple[int, int]]:
    """Spans of ``"..."`` / curly-quoted text (same line) and inline code spans, overlaps merged,
    sorted. Linear: each pattern is a single left-to-right scan with no nested quantifiers."""
    merged: List[Tuple[int, int]] = []
    for a, b in sorted(m.span() for rx in _QUOTE_RES for m in rx.finditer(text)):
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _inside(spans: Sequence[Tuple[int, int]], start: int, end: int) -> bool:
    i = bisect.bisect_right(spans, (start, float("inf"))) - 1
    return i >= 0 and spans[i][0] <= start and end <= spans[i][1]


def _prose_lines(masked: str, paths: Sequence[Tuple[int, str]], original: str) -> List[Tuple[int, str]]:
    """``(position, "path:N" or "path:A-B")`` for each prose line reference that can be bound to
    a path: the nearest path that precedes it, in the same sentence and paragraph and within
    ``PROSE_LINE_REACH`` characters; failing that, the one path of the reply when it has exactly one
    distinct path and that path was first written before the line (any distance). Anything else is
    ambiguous (it may mean another file) and is not extracted."""
    quoted = _quoted_spans(original)
    ordered = sorted(paths)
    starts = [pos for pos, _ in ordered]
    only = ordered[0] if ordered and len({p for _, p in ordered}) == 1 else None
    out: List[Tuple[int, str]] = []
    for m in _PROSE_LINE_RE.finditer(masked):
        first, last = int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
        if first < 1 or (last is not None and last < first):
            continue
        if _inside(quoted, m.start(), m.end()):
            continue  # an example the reply is quoting ("line 449"), not a claim
        path = None
        i = bisect.bisect_left(starts, m.start()) - 1
        if i >= 0:
            pos, near = ordered[i]
            gap = original[pos + len(near): m.start()]  # the unmasked text: a path's trailing full stop counts
            if len(gap) <= PROSE_LINE_REACH and not _SENTENCE_END_RE.search(gap):
                path = near
        if path is None and only is not None and only[0] < m.start():
            path = only[1]  # the one file the whole reply names, mentioned before this line
        if path is None:
            continue
        out.append((m.start(), f"{path}:{first}" if last is None or last == first else f"{path}:{first}-{last}"))
    return out


def extract_identifiers(text: Optional[str]) -> List[Identifier]:
    """Checkable identifiers of strict shapes in ``text``, without duplicates, at most
    ``MAX_IDENTIFIERS`` of at most ``MAX_IDENTIFIER_CHARS`` characters. The hashes, paths,
    ``file:line`` references, UUIDs and URLs come first, in order of appearance; then the prose
    line references (``line N`` bound to a path, kind ``line``); then the code names (kind
    ``symbol``). When there are more than the cap allows, the later group is the one cut."""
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
    path_positions: List[Tuple[int, str]] = []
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
            path_positions.append((m.start(), token))
            spans.append((m.start(), m.end()))
    masked = _mask(masked, spans)

    for m in _HEX_RE.finditer(masked):
        value = m.group(0)
        if re.search(r"[a-f]", value) and re.search(r"[0-9]", value):
            found.append((m.start(), value, "hex"))

    found.sort(key=lambda t: t[0])
    ordered = [(ident, kind) for _, ident, kind in found]
    ordered += [(ident, "line") for _, ident in sorted(_prose_lines(masked, path_positions, text))]
    ordered += [(ident, "symbol") for _, ident in _symbols_in(masked)]
    out: List[Identifier] = []
    seen = set()
    for ident, kind in ordered:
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
        if ident.kind == "line":  # a prose reference: every line it names must be shown
            path, lines = _line_parts(ident)
            return bool(lines) and all(self.contains(Identifier(f"{path}:{n}", "fileline"), strip_prefixes) for n in lines)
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


def _line_parts(ident: Identifier) -> Tuple[str, List[int]]:
    """``(path, [lines])`` of a ``fileline`` (one line) or ``line`` (one line, or both ends of a
    range) identifier; ``[]`` when the numbers do not parse."""
    path, _, tail = ident.text.rpartition(":")
    nums = [_as_int(part) for part in tail.split("-")]
    return path, ([n for n in nums if n is not None] if None not in nums else [])


@dataclass
class ToolSources:
    """What the tools of one turn returned and were asked, split by kind of tool.

    ``results[bucket]`` / ``args[bucket]`` are texts (bucket: ``read``, ``search``, ``other``);
    ``reads`` lists each ``read_file`` call as ``(target path, offset, limit)`` where offset and
    limit are ``None`` when the call did not give them."""

    results: Dict[str, str]
    args: Dict[str, str]
    reads: List[Tuple[str, Optional[int], Optional[int]]]


def tool_bucket(name: Optional[str]) -> str:
    """``read``, ``search`` or ``other`` (also for an unknown name: never silently "read")."""
    if name in READ_TOOLS:
        return "read"
    if name in SEARCH_TOOLS:
        return "search"
    return "other"


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_covers(offset: Optional[int], limit: Optional[int], line: int) -> bool:
    """Did a read with this offset (0-based, number of lines skipped) and limit cover the
    1-based ``line``? With neither given the read is taken to have covered the path as a whole."""
    if offset is None and limit is None:
        return True
    start = offset or 0
    if line <= start:
        return False
    return limit is None or line <= start + limit


READ_DEFAULT_LIMIT = 1000  # Deep Agents ``read_file``: offset 0, limit 1000 lines when not given
_READ_HEADER_RE = re.compile(r"^@@ lines (\d+)-(\d+)\b", re.M)


def _read_window(
    call_args: Dict[str, Any], result: str, target: str
) -> Tuple[str, Optional[int], Optional[int]]:
    """``(target, offset, limit)`` of the lines a ``read_file`` call really returned. The call's
    own offset and limit (defaults 0 and 1000, as the tool has them) bound the read; the result's
    ``@@ lines A-B`` header, when it has one, narrows it to the lines that came back (a result cut
    for size, or a file shorter than the limit), never widens it."""
    offset = max(_as_int(call_args.get("offset")) or 0, 0)
    limit = _as_int(call_args.get("limit"))
    limit = READ_DEFAULT_LIMIT if limit is None else limit
    m = _READ_HEADER_RE.search(result or "")
    if m:
        first, last = int(m.group(1)), int(m.group(2))
        end = min(offset + limit, last)
        offset = max(offset, first - 1)
        limit = max(end - offset, 0)
    return (target, offset, limit)


def _read_target_matches(target: str, path: str, strip_prefixes: Sequence[str]) -> bool:
    return _Haystack(target).contains(Identifier(path, "path"), strip_prefixes)


def _grouped_hit(text: str, path: str, line: int, strip_prefixes: Sequence[str]) -> bool:
    """Search output grouped by file (``path:`` then indented ``  N: text`` lines) shows ``path:N``
    without writing it in one piece."""
    variants = [v for v in _path_variants(path, strip_prefixes) if v]
    in_file = False
    row = re.compile(rf"^\s+{line}[:-]")
    for raw in (text or "").splitlines():
        if raw and not raw[0].isspace():
            head = raw.rstrip()
            head = head[:-1] if head.endswith(":") else None
            in_file = head is not None and any(
                head.lstrip("/") == v.lstrip("/") or head.endswith("/" + v.lstrip("/")) for v in variants
            )
        elif in_file and row.match(raw):
            return True
    return False


def _norm_file(path: str, strip_prefixes: Sequence[str]) -> str:
    return _path_variants(path, strip_prefixes)[-1]


def _same_file(a: str, b: str) -> bool:
    """Two normalised paths name one file when they are equal or one is the other's tail
    on a directory boundary (``src/x/a.py`` and ``/app/src/x/a.py``)."""
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _bare_file(name: str, sources: "ToolSources", strip_prefixes: Sequence[str]) -> str:
    """The file for a path written with no directory part. ``file`` is the one distinct
    file named ``name`` among the targets of this turn's successful reads and the paths in its search
    output; ``""`` when there is none or more than one. The name must be the whole last segment: ``grounding.py`` is not ``test_grounding.py``."""
    found: List[str] = [
        _norm_file(t, strip_prefixes) for t, _o, _l in sources.reads if t.rsplit("/", 1)[-1] == name
    ]
    pattern = re.compile(
        r"(?<![A-Za-z0-9_.@+~/-])(/?(?:[A-Za-z0-9_.@+~-]+/)+" + re.escape(name) + r")(?![A-Za-z0-9_])"
    )
    found += [_norm_file(m.group(1), strip_prefixes) for m in pattern.finditer(sources.results["search"])]
    distinct: List[str] = []
    for f in sorted(dict.fromkeys(found), key=len, reverse=True):
        if not any(_same_file(f, d) for d in distinct):
            distinct.append(f)
    return distinct[0] if len(distinct) == 1 else ""


def _classify_tool(
    ident: Identifier, sources: ToolSources, strip_prefixes: Sequence[str]
) -> Optional[str]:
    """``tool_read`` / ``tool_search`` / ``tool_other`` for an identifier found in some tool
    text of the turn, else ``None``. Read beats search beats other."""
    is_path = ident.kind in ("path", "fileline", "line")
    hays = {
        b: _Haystack(
            f"{sources.results[b]}\n{sources.args[b]}" if is_path and sources.args[b] else sources.results[b]
        )
        for b in ("read", "search", "other")
    }
    if is_path:
        path, lines = ident.text, []
        if ident.kind in ("fileline", "line"):
            path, lines = _line_parts(ident)
            if not lines:
                return None
        bare_file = ""
        if "/" not in path:  # a bare filename: it is the one file of that name this turn saw, or nothing
            bare_file = _bare_file(path, sources, strip_prefixes)
        for target, offset, limit in sources.reads:
            if "/" not in path:
                same = bool(bare_file) and _same_file(_norm_file(target, strip_prefixes), bare_file)
            else:
                same = _read_target_matches(target, path, strip_prefixes)
            # A range is read only if the window covers both of its ends.
            if same and all(
                _read_covers(offset, limit, n) for n in lines
            ):
                return "tool_read"
        # Not read (or not that line): a path seen in read output (an import, a reference) is
        # no more than seen, so it never counts as read.
        for bucket, label in (("search", "tool_search"), ("read", "tool_other"), ("other", "tool_other")):
            if ident.kind == "line":
                hit = all(
                    hays[bucket].contains(Identifier(f"{path}:{n}", "fileline"), strip_prefixes)
                    or (bucket == "search" and _grouped_hit(sources.results[bucket], path, n, strip_prefixes))
                    for n in lines
                )
            else:
                hit = hays[bucket].contains(ident, strip_prefixes) or (
                    bucket == "search" and bool(lines)
                    and _grouped_hit(sources.results[bucket], path, lines[0], strip_prefixes)
                )
            if hit:
                return label
        return None
    for bucket, label in (("read", "tool_read"), ("search", "tool_search"), ("other", "tool_other")):
        if hays[bucket].contains(ident, strip_prefixes):
            return label
    return None


@functools.lru_cache(maxsize=1)
def _own_tool_names() -> frozenset:
    """Names of the stock and in-process tools the agent can call (cheap; empty if unavailable).
    A tool from an MCP server is not listed here: it counts when the system prompt names it."""
    try:
        from .tool_names import STOCK_TOOL_NAMES, in_process_tool_names

        return frozenset(STOCK_TOOL_NAMES) | in_process_tool_names()
    except Exception:  # pragma: no cover - the floor is the prompt text
        return frozenset()


def _line_path_label(
    ident: Identifier, rest: Sequence[Tuple[str, "_Haystack"]], strip_prefixes: Sequence[str]
) -> str:
    """``user`` / ``earlier`` / ``prompt`` when the path part of a line item is named in that
    text as a ``path`` item would be, else ``none``. A bare filename counts only when the text
    names one distinct file of that name by a directory path (or none, only the bare name)."""
    path, _ = _line_parts(ident)
    if not path:
        return "none"
    pident = Identifier(path, "path")
    for name, hay in rest:
        if "/" not in path:
            pattern = re.compile(
                r"(?<![A-Za-z0-9_.@+~/-])(/?(?:[A-Za-z0-9_.@+~-]+/)+" + re.escape(path) + r")(?![A-Za-z0-9_])"
            )
            distinct: List[str] = []
            for f in sorted(
                dict.fromkeys(_norm_file(m.group(1), strip_prefixes) for m in pattern.finditer(hay.text)),
                key=len,
                reverse=True,
            ):
                if not any(_same_file(f, d) for d in distinct):
                    distinct.append(f)
            if len(distinct) > 1:
                continue
        if hay.contains(pident, strip_prefixes):
            return name
    return "none"


def classify(
    identifiers: Sequence[Identifier],
    *,
    tool_text: str = "",
    tool_args_text: str = "",
    user_text: str = "",
    earlier_text: str = "",
    prompt_text: Optional[str] = "",
    strip_prefixes: Sequence[str] = (),
    tool_sources: Optional[ToolSources] = None,
) -> List[Dict[str, str]]:
    """``[{text, kind, class}]``, first matching class wins (tool, user, earlier, prompt,
    none). ``tool_text`` is the tool results; ``tool_args_text`` (call arguments) grounds
    file paths only. With ``tool_sources`` the tool class is split into ``tool_read``,
    ``tool_search`` and ``tool_other`` (``tool_text`` and ``tool_args_text`` are then unused);
    without it the single legacy class ``tool`` is used."""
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
        tool_label: Optional[str]
        if tool_sources is not None:
            tool_label = _classify_tool(ident, tool_sources, strip_prefixes)
        else:
            tool_hay = with_args if ident.kind in ("path", "fileline", "line") else results
            tool_label = LEGACY_TOOL_CLASS if tool_hay.contains(ident, strip_prefixes) else None
        if tool_label:
            label = tool_label
        else:
            for name, hay in rest:
                if hay.contains(ident, strip_prefixes):
                    label = name
                    break
            if label == "none" and ident.kind in ("line", "fileline"):
                # No tool grounded the line this turn: its file may still have been named by the
                # user, earlier in the chat or in the prompt. Never a tool class.
                label = _line_path_label(ident, rest, strip_prefixes)
        if label == "none" and ident.kind == "symbol" and ident.text in _own_tool_names():
            label = "prompt"  # a tool the agent can call is in its own tool list, not a made-up name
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


def _call_list(message: Any) -> List[Tuple[Optional[str], Optional[str], Any]]:
    """``(id, name, args)`` of each tool call an AI message makes (``tool_calls``, provider
    ``additional_kwargs`` and ``tool_use`` content blocks; the same call is returned once)."""
    out: List[Tuple[Optional[str], Optional[str], Any]] = []
    calls = _get(message, "tool_calls")
    if isinstance(calls, (list, tuple)):
        for call in calls:
            g = (lambda k: call.get(k)) if isinstance(call, dict) else (lambda k: getattr(call, k, None))
            out.append((g("id"), g("name"), g("args")))
    extra = _get(message, "additional_kwargs")
    if isinstance(extra, dict) and isinstance(extra.get("tool_calls"), (list, tuple)):
        for call in extra["tool_calls"]:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict):
                args: Any = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        pass
                out.append((call.get("id"), fn.get("name"), args))
    content = _get(message, "content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") in ("tool_use", "function_call", "tool_call"):
                out.append((part.get("id"), part.get("name"), part.get("input") or part.get("args")))
    seen = set()
    unique = []
    for cid, name, args in out:
        key = cid or (name, _dump(args))
        if key in seen:
            continue
        seen.add(key)
        unique.append((cid, name, args))
    return unique


def tool_sources_of(turn_messages: Sequence[Any]) -> ToolSources:
    """Tool results and call arguments of one turn, split into reading, searching and other
    tools by the name of the tool (a result takes the name of its call when it carries none)."""
    names: Dict[str, str] = {}
    calls: List[Tuple[Optional[str], Optional[str], Any]] = []
    for m in turn_messages or ():
        if _is_tool_message(m):
            continue
        for call in _call_list(m):
            calls.append(call)
            if call[0] and isinstance(call[1], str):
                names[str(call[0])] = call[1]
    results: Dict[str, List[str]] = {"read": [], "search": [], "other": []}
    args: Dict[str, List[str]] = {"read": [], "search": [], "other": []}
    reads: List[Tuple[str, Optional[int], Optional[int]]] = []
    answers: Dict[str, Tuple[bool, str]] = {}  # call id -> (succeeded, result text)
    for m in turn_messages or ():
        if not _is_tool_message(m):
            continue
        name = _get(m, "name")
        call_id = str(_get(m, "tool_call_id") or "")
        if not isinstance(name, str) or not name:
            name = names.get(call_id)
        text = _content_text(_get(m, "content"))
        failed = _get(m, "status") == "error" or text.lstrip().startswith("Error")
        if call_id:
            answers[call_id] = (not failed, text)
        if text:
            # A failed result says nothing was read: it is "other" whatever tool it came from.
            results["other" if failed else tool_bucket(name)].append(text)
    for cid, name, call_args in calls:
        if call_args:
            args[tool_bucket(name)].append(_dump(call_args))
        if name == READ_FILE_TOOL and isinstance(call_args, dict):
            target = next((call_args[k] for k in _PATH_ARG_KEYS if isinstance(call_args.get(k), str)), None)
            answer = answers.get(str(cid or ""))
            # Only a read that returned counts (no result: rejected or interrupted; or it failed).
            if target and answer and answer[0]:
                reads.append(_read_window(call_args, answer[1], target))
    return ToolSources(
        results={k: "\n".join(v) for k, v in results.items()},
        args={k: "\n".join(v) for k, v in args.items()},
        reads=reads,
    )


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
    delegate_chat: bool = False,
) -> Dict[str, Any]:
    """The row's content: ``{tool_calls, local_turn, clean_chat, partial, delegate_chat,
    identifiers, counts, items}`` (``counts`` has the three ``tool_*`` classes, never ``tool``). ``clean_chat``: nothing outside ran in the chat up to and including this turn
    (decided by the caller, fail-closed); ``partial``: the turn's tool messages are incomplete
    (a resumed approval)."""
    idents = extract_identifiers(_bounded(final_text, MAX_FINAL_CHARS))
    sources = tool_sources_of(turn_messages)
    sources.results = {k: _bounded(v, MAX_SOURCE_CHARS) for k, v in sources.results.items()}
    sources.args = {k: _bounded(v, MAX_SOURCE_CHARS) for k, v in sources.args.items()}
    items = classify(
        idents,
        tool_sources=sources,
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
        "delegate_chat": bool(delegate_chat),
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
        delegate = False
        try:  # a delegate chat is flagged on the chat node, sticky; fails closed (not delegate)
            check = getattr(store, "chat_delegate", None)
            delegate = check is not None and (await check(str(chat_id))) is not None
        except Exception:
            delegate = False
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
            delegate_chat=bool(delegate),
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
_SAFE_LINE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@+/-]{0,79}:\d{1,6}(-\d{1,6})?")
_SAFE_SYMBOL = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,79}")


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
    if kind == "symbol":
        return bool(_SAFE_SYMBOL.fullmatch(text))
    pattern = _SAFE_LINE if kind == "line" else _SAFE_PATH
    return bool(pattern.fullmatch(text)) and ".." not in text and "//" not in text


def _repo_rooted(item: Dict[str, Any]) -> Dict[str, Any]:
    """The agent's sandbox writes repo paths as ``/agent/src/x.py`` (rooted at the repo). For a
    ``path`` / ``line`` / ``fileline`` item whose text is one leading ``/`` and then a known repo
    directory (``_DIR_ROOTS``), show the repo-relative form, which is what ``model_safe`` accepts for
    both kinds. Any other absolute path (``/etc/...``) is left as is, so it stays withheld."""
    text = item.get("text")
    if item.get("kind") in ("path", "line", "fileline") and isinstance(text, str) and text.startswith("/"):
        if text[1:].split("/", 1)[0].lower() in _DIR_ROOTS and not text.startswith("//"):
            return dict(item, text=text[1:])
    return item


def _rate(none: int, total: int) -> Optional[float]:
    return round(none / total, 4) if total else None


def _split(turns: int, identifiers: int, none: int) -> Dict[str, Any]:
    return {"turns": turns, "identifiers": identifiers, "none": none, "none_rate": _rate(none, identifiers)}


def _totals(agg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The counts of one aggregate (all chats, or without delegate chats) as data."""
    agg = agg or {}
    g = lambda k: int(agg.get(k) or 0)  # noqa: E731
    classes = {
        "tool": g("n_tool"), "user": g("n_user"), "earlier": g("n_earlier"),
        "prompt": g("n_prompt"), "none": g("n_none"),
    }
    total = g("identifiers")
    return {
        "turns": g("turns"),
        "turns_with_identifiers": g("turns_with_identifiers"),
        "identifiers": total,
        "classes": classes,
        "none_rate": _rate(classes["none"], total),
        # The ``tool`` count split by what the tool gave; rows from before the split are counted
        # in ``classes.tool`` and ``not_recorded`` only.
        "tool_split": {
            "read": g("n_tool_read"),
            "search": g("n_tool_search"),
            "other": g("n_tool_other"),
            "not_recorded": g("n_tool_unsplit"),
        },
        "without_tool_calls": _split(g("turns_no_tools"), g("ids_no_tools"), g("none_no_tools")),
        "with_tool_calls": _split(g("turns_tools"), g("ids_tools"), g("none_tools")),
    }


def summarize(
    agg: Optional[Dict[str, Any]],
    recent: Sequence[Dict[str, Any]],
    *,
    days: int,
    for_model: bool,
    agg_non_delegate: Optional[Dict[str, Any]] = None,
    recent_turns: Sequence[Dict[str, Any]] = (),
    kind_counts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """The report as data. ``agg`` is the store's aggregate over the window and ``recent`` its
    newest rows with at least one ``none`` identifier (``chat_id``, ``created_at``,
    ``clean_chat``, ``items``). ``agg_non_delegate`` is the same aggregate without delegate
    chats. ``for_model`` restricts the listed identifiers to
    ``model_safe`` shapes (paths only from rows whose ``clean_chat`` is true; a hash or
    UUID, which can spell no words, from any turn)."""
    agg = agg or {}
    g = lambda k: int(agg.get(k) or 0)  # noqa: E731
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
            if for_model:
                item = _repo_rooted(item)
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
    out = _totals(agg)
    non_delegate = _totals(agg_non_delegate) if agg_non_delegate is not None else None
    out.update(
        {
            "days": days,
            "recent_none": listed,
            "withheld_none": withheld if for_model else 0,
            "partial_turns": g("partial_turns"),
            "excluding_delegate_chats": non_delegate,
            "delegate_turns": max(out["turns"] - non_delegate["turns"], 0) if non_delegate else 0,
            "recent_turns": [_turn_view(r) for r in list(recent_turns)[:RECENT_TURNS_SHOWN]],
            "by_kind": _by_kind(kind_counts),
        }
    )
    return out


_KIND_COLUMNS = (
    ("read", ("tool_read",)), ("search only", ("tool_search",)),
    ("other tool", ("tool_other",)), ("user/earlier/prompt", ("user", "earlier", "prompt")),
    ("found nowhere", ("none",)),
)


def _by_kind(kind_counts: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Counts per identifier kind and class group, all chats; numbers and kind names only.
    ``None`` when the store gave nothing. Kinds not in ``KINDS`` are folded into ``other``;
    ``tool`` rows from before the split are kept apart as ``tool_unsplit``."""
    if kind_counts is None:
        return None
    kinds: Dict[str, Dict[str, int]] = {}
    for cell in kind_counts.get("cells") or ():
        kind = cell.get("kind") if cell.get("kind") in KINDS else "other"
        row = kinds.setdefault(kind, {label: 0 for label, _ in _KIND_COLUMNS} | {"tool_unsplit": 0})
        n, cls = int(cell.get("n") or 0), cell.get("class")
        if cls == "tool":
            row["tool_unsplit"] += n
        for label, classes in _KIND_COLUMNS:
            if cls in classes:
                row[label] += n
    order = [k for k in (*KINDS, "other") if k in kinds]
    return {
        "kinds": {k: kinds[k] for k in order},
        "turns_without_items": int(kind_counts.get("turns_without_items") or 0),
    }


_TURN_CLASS_LABELS = (
    ("tool_read", "read"), ("tool_search", "search only"), ("tool_other", "other tool"),
    ("tool", "tool (not split)"), ("user", "user"), ("earlier", "earlier"), ("prompt", "prompt"),
    ("none", "none"),
)


def _local_minute(stamp: Any) -> str:
    if isinstance(stamp, datetime):
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone()
        return stamp.strftime("%Y-%m-%d %H:%M")
    return str(stamp or "")[:16]


def _turn_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """One recorded turn as data: its time (server local, to the minute), the count per class, and
    the identifiers that are ``none`` or ``tool_search`` (at most ``TURN_IDENTIFIERS_SHOWN``).
    Hashes and UUIDs (lower case) may be named from any turn; paths, ``path:N`` lines and symbols
    only from a row with ``clean_chat`` true, else they are only counted (``withheld``). A URL or
    anything of another shape is never named (``not_shown``)."""
    items = [i for i in (row.get("items") or ()) if isinstance(i, dict)]
    counts = {c: 0 for c, _ in _TURN_CLASS_LABELS}
    for item in items:
        if item.get("class") in counts:
            counts[item["class"]] += 1
    clean = row.get("clean_chat") is True
    listed: List[Dict[str, str]] = []
    withheld = not_shown = more = 0
    for item in items:
        if item.get("class") not in ("none", "tool_search"):
            continue
        kind, shown = item.get("kind"), _repo_rooted(item)
        if kind in ("hex", "uuid") and isinstance(item.get("text"), str):
            shown = dict(item, text=item["text"].lower())
        if kind == "url" or not model_safe(shown):
            not_shown += 1
        elif kind not in ("hex", "uuid") and not clean:
            withheld += 1
        elif len(listed) >= TURN_IDENTIFIERS_SHOWN:
            more += 1
        else:
            listed.append({"text": shown["text"], "kind": str(kind), "class": str(item["class"])})
    return {
        "when": _local_minute(row.get("created_at")),
        "identifiers": len(items),
        "counts": {c: n for c, n in counts.items() if n},
        "listed": listed,
        "withheld": withheld,
        "not_shown": not_shown,
        "more": more,
    }


def _pct(rate: Optional[float]) -> str:
    return "n/a" if rate is None else f"{round(rate * 100)}%"


def _share(part: int, whole: int) -> str:
    return _pct(round(part / whole, 4) if whole else None)


READ_CLASS_NOTE = (
    "A `read` class means the content was opened in that turn, not that the description of it is correct."
)

SEARCH_ONLY_NOTE = (
    '"search only" means the identifier appeared in search or listing output but the content was '
    "not read in that turn."
)


def _totals_lines(t: Dict[str, Any]) -> List[str]:
    c, a, b, ts = t["classes"], t["without_tool_calls"], t["with_tool_calls"], t["tool_split"]
    split_total = ts["read"] + ts["search"] + ts["other"]
    lines = [
        f"Identifiers: {t['identifiers']} (tool {c['tool']}, user {c['user']}, earlier {c['earlier']}, "
        f"prompt {c['prompt']}, none {c['none']}); share with none: {_pct(t['none_rate'])}.",
    ]
    if c["tool"]:
        if split_total:
            lines.append(
                f"Of the {c['tool']} tool identifiers: read {ts['read']} ({_share(ts['read'], split_total)}), "
                f"search only {ts['search']} ({_share(ts['search'], split_total)}), "
                f"other tool {ts['other']} ({_share(ts['other'], split_total)})"
                + (
                    f"; {ts['not_recorded']} not split (recorded before this version)."
                    if ts["not_recorded"] else "."
                )
            )
        else:
            lines.append(
                f"Of the {c['tool']} tool identifiers: not recorded before this version "
                "(no read / search only / other split)."
            )
    lines += [
        f"Turns without tool calls: {a['turns']} turns, {a['identifiers']} identifiers, {a['none']} none "
        f"({_pct(a['none_rate'])}).",
        f"Turns with tool calls: {b['turns']} turns, {b['identifiers']} identifiers, {b['none']} none "
        f"({_pct(b['none_rate'])}).",
    ]
    return lines


def report_text(summary: Dict[str, Any]) -> str:
    """The tool's output: the fixed header, counts, and the listed identifiers (each one a
    strict-shape string written by code; never a sentence)."""
    c = summary["classes"]
    lines = [
        HEADER,
        "",
        f"Last {summary['days']} days: {summary['turns']} turns recorded, "
        f"{summary['turns_with_identifiers']} with at least one identifier.",
        "All chats:",
        *_totals_lines(summary),
    ]
    non = summary.get("excluding_delegate_chats")
    if non is not None:
        lines += [
            f"Excluding delegate chats ({summary.get('delegate_turns', 0)} turns in delegate chats left out; "
            f"{non['turns']} turns recorded, {non['turns_with_identifiers']} with at least one identifier):",
            *_totals_lines(non),
        ]
    lines.append(SEARCH_ONLY_NOTE)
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
    by_kind = summary.get("by_kind")
    if by_kind and (by_kind["kinds"] or by_kind["turns_without_items"]):
        lines += ["", "By kind (all chats; counts of identifiers):"]
        for kind, row in by_kind["kinds"].items():
            lines.append(
                f"  {kind}: " + ", ".join(f"{label} {row[label]}" for label, _ in _KIND_COLUMNS)
                + (f", tool not split {row['tool_unsplit']}" if row["tool_unsplit"] else "")
            )
        if by_kind["turns_without_items"]:
            lines.append(f"{by_kind['turns_without_items']} turn(s) without per-kind data")
    turns = summary.get("recent_turns") or []
    if turns:
        lines += ["", f"Most recent turns with identifiers (newest first, at most {RECENT_TURNS_SHOWN}):"]
        for t in turns:
            labels = dict(_TURN_CLASS_LABELS)
            lines.append(
                f"- {t['when']}: {t['identifiers']} identifiers ("
                + ", ".join(f"{labels[c]} {n}" for c, n in t["counts"].items())
                + ")"
            )
            for cls, label in (("none", "found nowhere"), ("tool_search", "search only")):
                names = [e["text"] for e in t["listed"] if e["class"] == cls]
                if names:
                    lines.append(f"    {label}: " + ", ".join(names))
            if t["more"]:
                lines.append(f"    ({t['more']} more not shown)")
            if t["withheld"]:
                lines.append(f"    {t['withheld']} names withheld: this chat had outside content (counted, not shown)")
            if t["not_shown"]:
                lines.append(f"    {t['not_shown']} more not shown (URLs or other shapes)")
    lines += ["", READ_CLASS_NOTE]
    return "\n".join(lines)
