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


def diagnose_not_found(content: str, old_string: str) -> str:
    """The hint for an ``old_string`` that matched nowhere ("" when there is nothing to say)."""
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
        return (
            f"A match ignoring whitespace was found at lines {a + 1}–{b + 1} "
            f"(spaces, tabs or line endings differ from old_string):\n{_fmt(lines, a, min(m, SHOW_LINES))}"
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
    text = (
        f"Closest region: lines {i + 1}–{i + n}, {round(ratio * 100)}% similar:\n"
        f"{_fmt(lines, i, min(n, SHOW_LINES))}"
    )
    for k in range(min(m, n)):
        if lines[i + k] != old[k]:
            text += (
                f"\nFirst differing line {i + k + 1}: file has `{_clip(lines[i + k])}`, "
                f"old_string has `{_clip(old[k])}`."
            )
            break
    return text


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
