"""A diagnostic for ``edit_file`` when ``old_string`` does not match.

Deep Agents' ``edit_file`` fails with a flat ``Error: String not found in file: '...'`` (or
``Error: String '...' appears N times in file...``) and the model has to ``read_file`` again to
find out why. ``EditDiagnosticMiddleware`` appends a short hint to those two results: where a
whitespace-insensitive match is, or the closest region of the file, or the line numbers of
every match. It never changes whether the edit happened and never writes: it reads the file
through the SAME backend and the same read permission rules as ``read_file`` (a file the agent
cannot read gets no hint). Any error in the diagnostic returns the original result.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
import time
from typing import Any, Awaitable, Callable, List, Optional, Tuple

from langchain.agents.middleware import AgentMiddleware

logger = logging.getLogger(__name__)

TOOL = "edit_file"
NOT_FOUND = "Error: String not found in file"
MULTIPLE = "Error: String '"
MAX_LINES = 20_000
MAX_BYTES = 2_000_000
MAX_HINT_CHARS = 1_500
SHOW_LINES = 12
MAX_MATCHES = 10
LINE_CLIP = 140
MIN_SIMILARITY = 0.4
TIME_BUDGET_S = 1.5

_RUNS = re.compile(r"[ \t]+")


def _norm_line(line: str) -> str:
    return _RUNS.sub(" ", line).strip()


def _split(text: str) -> List[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _old_lines(old: str) -> List[str]:
    lines = _split(old)
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    return lines


def _fmt(lines: List[str], start: int, count: int) -> str:
    """``count`` lines from 0-based ``start``, numbered like read_file (``%6d<TAB>``)."""
    out = []
    for i in range(start, min(start + count, len(lines))):
        text = lines[i]
        if len(text) > LINE_CLIP:
            text = text[:LINE_CLIP] + "..."
        out.append(f"{i + 1:6d}\t{text}")
    return "\n".join(out)


def _window_matches(norm: List[str], target: List[str]) -> List[int]:
    m = len(target)
    if not m or m > len(norm):
        return []
    if m == 1:
        needle = target[0]
        if not needle:
            return []
        return [i for i, line in enumerate(norm) if needle in line]
    first = target[0]
    return [
        i for i in range(len(norm) - m + 1)
        if norm[i] == first and norm[i : i + m] == target
    ]


def _exact_starts(content: str, old: str) -> List[int]:
    """0-based line numbers where each exact occurrence of ``old`` starts."""
    starts, pos = [], content.find(old)
    while pos != -1 and len(starts) < MAX_MATCHES + 1:
        starts.append(content.count("\n", 0, pos))
        pos = content.find(old, pos + max(1, len(old)))
    return starts


def _closest(norm: List[str], target: List[str]) -> Optional[Tuple[int, float]]:
    m = len(target)
    if not m or not norm:
        return None
    m = min(m, len(norm))
    deadline = time.monotonic() + TIME_BUDGET_S
    best, best_i = 0.0, -1
    sm = difflib.SequenceMatcher(autojunk=False)
    if len(target) == 1:
        sm.set_seq2(target[0])
        for i, line in enumerate(norm):
            if not line:
                continue
            sm.set_seq1(line)
            if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
                continue
            r = sm.ratio()
            if r > best:
                best, best_i = r, i
            if i % 256 == 0 and time.monotonic() > deadline:
                break
        return (best_i, best) if best_i >= 0 else None
    sm.set_seq2(target)
    for i in range(len(norm) - m + 1):
        sm.set_seq1(norm[i : i + m])
        if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
            continue
        r = sm.ratio()
        if r > best:
            best, best_i = r, i
            if r == 1.0:
                break
        if i % 256 == 0 and time.monotonic() > deadline:
            break
    return (best_i, best) if best_i >= 0 else None


def _clip(text: str, n: int = 100) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n] + "..."


def _ranges(nums: List[int]) -> str:
    """1-based line numbers as ``1\u20132, 5``."""
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}\u2013{nums[j]}")
        i = j + 1
    return ", ".join(out)


def _lines_word(spec: str) -> str:
    return f"line {spec}" if spec.isdigit() else f"lines {spec}"


def _lead(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _kind_of(lead: str) -> str:
    if not lead:
        return "none"
    return "tabs" if set(lead) == {"\t"} else "spaces" if set(lead) == {" "} else "mixed"


def _describe(lead: str) -> str:
    kind = _kind_of(lead)
    return "no indentation" if kind == "none" else f"{len(lead)} {kind}"


def whitespace_differences(file_lines: List[str], old_lines: List[str], start: int,
                           file_crlf: bool = False, old_crlf: bool = False) -> List[str]:
    """What differs between matched file lines and old_string lines (at most three short lines)."""
    notes: List[str] = []
    if file_crlf and not old_crlf:
        notes.append("line endings: the file has CRLF (\\r\\n), old_string has LF.")
    elif old_crlf and not file_crlf:
        notes.append("line endings: old_string has CRLF (\\r\\n), the file uses LF.")
    groups: dict = {}
    trailing_file: List[int] = []
    trailing_old: List[int] = []
    inner: List[int] = []
    for k, (fl, ol) in enumerate(zip(file_lines, old_lines)):
        n = start + k + 1
        if _lead(fl) != _lead(ol):
            groups.setdefault((_lead(fl), _lead(ol)), []).append(n)
        if fl != fl.rstrip(" \t") and ol == ol.rstrip(" \t"):
            trailing_file.append(n)
        elif ol != ol.rstrip(" \t") and fl == fl.rstrip(" \t"):
            trailing_old.append(n)
        if fl.strip() != ol.strip() and _norm_line(fl) == _norm_line(ol):
            inner.append(n)
    for (fl, ol), nums in list(groups.items())[:2]:
        fk, ok = _kind_of(fl), _kind_of(ol)
        if fk != ok and {fk, ok} == {"tabs", "spaces"}:
            notes.append(f"indentation: the file uses {fk}, old_string uses {ok} ({_lines_word(_ranges(nums))}).")
        else:
            notes.append(
                f"indentation: file has {_describe(fl)} on {_lines_word(_ranges(nums))}, old_string has {_describe(ol)}."
            )
    if trailing_file:
        notes.append(f"trailing spaces in the file on {_lines_word(_ranges(trailing_file))}.")
    if trailing_old:
        notes.append(f"old_string has trailing spaces on {_lines_word(_ranges(trailing_old))}.")
    if inner:
        notes.append(f"spacing inside the line differs on {_lines_word(_ranges(inner))}.")
    return notes[:3]


def _fence(text: str) -> str:
    longest = max((len(r) for r in re.findall(r"`+", text)), default=0)
    mark = "`" * max(3, longest + 1)
    return f"{mark}\n{text}\n{mark}"


COPY_LABEL = "Exact text in the file (copy as old_string):"
CLIP_MARK = "\n... [clipped]"


def _assemble(head: str, notes: List[str], numbered: str, exact: str, tail: str = "") -> str:
    """head + notes + numbered view + copyable block, within MAX_HINT_CHARS (the numbered view goes first)."""
    top = "\n".join([head, *notes]) if notes else head

    def build(num: str, ex: str) -> str:
        parts = [top]
        if num:
            parts.append(num)
        parts.append(f"{COPY_LABEL}\n{_fence(ex)}")
        if tail:
            parts.append(tail)
        return "\n".join(parts)

    out = build(numbered, exact)
    if len(out) <= MAX_HINT_CHARS:
        return out
    out = build("", exact)
    while len(out) > MAX_HINT_CHARS and len(exact) > 40:
        over = len(out) - MAX_HINT_CHARS
        exact = exact[: max(20, len(exact) - over - len(CLIP_MARK))].rstrip("\n")
        out = build("", exact + CLIP_MARK)
    return out


def diagnose_not_found(content: str, old_string: str) -> str:
    """The hint for an ``old_string`` that matched nowhere ("" when there is nothing to say)."""
    file_crlf = "\r\n" in content
    old_crlf = "\r\n" in old_string
    lines = _split(content)
    old = _old_lines(old_string)
    if not old:
        return ""
    norm = [_norm_line(x) for x in lines]
    target = [_norm_line(x) for x in old]
    hits = _window_matches(norm, target)
    m = len(old)
    if len(hits) == 1:
        a = hits[0]
        b = a + m - 1
        notes = whitespace_differences(lines[a : a + m], old, a, file_crlf, old_crlf)
        exact = "\n".join(lines[a : a + m])
        return _assemble(
            f"A match ignoring whitespace was found at lines {a + 1}\u2013{b + 1}:",
            notes, _fmt(lines, a, min(m, SHOW_LINES)), exact,
        )
    if len(hits) > 1:
        shown = ", ".join(str(h + 1) for h in hits[:MAX_MATCHES])
        return (
            f"Ignoring whitespace, old_string matches at {len(hits)} places "
            f"(starting at lines {shown}); add surrounding context to make it unique."
        )
    found = _closest(norm, target)
    if not found or found[1] < MIN_SIMILARITY:
        return "No region of the file is similar to old_string; read_file to see the current content."
    i, ratio = found
    n = min(m, len(lines) - i)
    tail = ""
    for k in range(min(m, n)):
        if lines[i + k] != old[k]:
            tail = (
                f"First differing line {i + k + 1}: file has `{_clip(lines[i + k], 60)}`, "
                f"old_string has `{_clip(old[k], 60)}`."
            )
            break
    return _assemble(
        f"Closest region: lines {i + 1}\u2013{i + n}, {round(ratio * 100)}% similar:",
        [], _fmt(lines, i, min(n, SHOW_LINES)), "\n".join(lines[i : i + n]), tail,
    )


def diagnose_multiple(content: str, old_string: str) -> str:
    old = _split(old_string)
    flat = "\n".join(old)
    starts = _exact_starts(content.replace("\r\n", "\n").replace("\r", "\n"), flat)
    if len(starts) < 2:
        return ""
    shown = ", ".join(str(s + 1) for s in starts[:MAX_MATCHES])
    more = " (and more)" if len(starts) > MAX_MATCHES else ""
    return (
        f"The matches start at lines {shown}{more}. Add surrounding context to old_string "
        "so it is unique, or pass replace_all=true."
    )


def build_hint(content: str, old_string: str, kind: str) -> str:
    if kind == "multiple":
        return diagnose_multiple(content, old_string)
    return diagnose_not_found(content, old_string)


def _kind(result: Any) -> Optional[str]:
    if getattr(result, "status", None) != "error":
        return None
    text = getattr(result, "content", None)
    if not isinstance(text, str):
        return None
    if text.startswith(NOT_FOUND):
        return "not_found"
    if text.startswith(MULTIPLE) and " times in file" in text[-250:]:
        return "multiple"
    return None


def _append(result: Any, hint: str) -> Any:
    hint = hint.strip()
    if not hint:
        return result
    if len(hint) > MAX_HINT_CHARS:
        hint = hint[: MAX_HINT_CHARS - 3] + "..."
    return result.model_copy(update={"content": f"{result.content}\n\n{hint}"})


def _text_of(read: Any) -> Optional[str]:
    """The raw text of a backend read, or None (error, binary, over the size cap, paginated)."""
    if getattr(read, "error", None):
        return None
    data = getattr(read, "file_data", None)
    if not data or data.get("encoding") != "utf-8":
        return None
    text = data.get("content")
    if not isinstance(text, str) or len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        return None
    if getattr(read, "next_offset", None) is not None:
        return None
    total = getattr(read, "total_lines", None)
    if total is not None and total > MAX_LINES:
        return None
    if "\x00" in text:
        return None
    return text


class EditDiagnosticMiddleware(AgentMiddleware):
    """Append a "why" to ``edit_file``'s not-found / multiple-match failures.

    ``backend_factory`` returns the Deep Agents backend the file tools use and
    ``permissions`` are their ``FilesystemPermission`` rules; both are the agent's own, so
    virtual paths and read denials behave exactly as for ``read_file``.
    """

    def __init__(self, backend_factory: Callable[[], Any], permissions: Optional[List[Any]] = None):
        super().__init__()
        self._factory = backend_factory
        self._permissions = permissions or []
        self._backend: Any = None

    def _get_backend(self) -> Any:
        if self._backend is None:
            self._backend = self._factory()
        return self._backend

    def _target(self, request: Any, result: Any) -> Optional[Tuple[str, str, str]]:
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") != TOOL:
            return None
        kind = _kind(result)
        args = call.get("args") or {}
        path, old = args.get("file_path"), args.get("old_string")
        if kind is None or not isinstance(path, str) or not isinstance(old, str) or not old:
            return None
        if kind == "multiple" and args.get("replace_all"):
            return None
        from deepagents.middleware.filesystem import _permission_error, validate_path

        path = validate_path(path)
        if self._permissions and _permission_error(
            self._permissions, "read", self._get_backend(), path
        ):
            return None
        return path, old, kind

    def _sync(self, request: Any, result: Any) -> Any:
        try:
            target = self._target(request, result)
            if target is None:
                return result
            path, old, kind = target
            content = _text_of(self._get_backend().read(path, 0, MAX_LINES + 1))
            return result if content is None else _append(result, build_hint(content, old, kind))
        except Exception:  # a diagnostic must never fail the tool call
            logger.debug("edit_file diagnostic failed", exc_info=True)
            return result

    async def _async(self, request: Any, result: Any) -> Any:
        try:
            target = self._target(request, result)
            if target is None:
                return result
            path, old, kind = target
            content = _text_of(await self._get_backend().aread(path, 0, MAX_LINES + 1))
            if content is None:
                return result
            hint = await asyncio.to_thread(build_hint, content, old, kind)
            return _append(result, hint)
        except Exception:
            logger.debug("edit_file diagnostic failed", exc_info=True)
            return result

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        result = handler(request)
        if (getattr(request, "tool_call", None) or {}).get("name") != TOOL:
            return result
        return self._sync(request, result)

    async def awrap_tool_call(
        self, request: Any, handler: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        result = await handler(request)
        if (getattr(request, "tool_call", None) or {}).get("name") != TOOL:
            return result
        return await self._async(request, result)
