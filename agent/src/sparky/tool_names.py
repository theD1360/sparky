"""The one place that decides the name the model sees for an MCP tool.

Tools get their bare name (``fetch``, ``git_status``), never a server prefix, unless
the bare name is taken. Resolution order, deterministic whatever the load order:

1. stock Deep Agents tools and Sparky's in-process tools (``read_file``, ``remember``...)
   always keep their name;
2. tools of built-in (system-configured) servers, servers in name order;
3. tools of user-added servers, servers in name order.

The loser of a collision is exposed as ``<server>_<tool>`` (a tool name that already
starts with ``<server>_`` is not prefixed twice). When that is taken too, the tool is
skipped and a warning is logged. A user-added server can never take a name that a
built-in gate treats as allowed (the git read-only set), bare or prefixed.

Gates and allow-sets decide by ``(server, original tool name)`` identity through the
``ToolRegistry`` the toolchain builds, not by the exposed string alone.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

# Deep Agents 0.7.x tools (filesystem, shell, planning, sub-agents, async sub-agents,
# context compaction). Never renamed, never shadowed.
STOCK_TOOL_NAMES = frozenset(
    {
        "ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep",
        "execute", "task", "write_todos", "compact_conversation",
        "start_async_task", "check_async_task", "update_async_task",
        "cancel_async_task", "list_async_tasks",
    }
)

# ``tool.metadata[ORIGIN_METADATA_KEY]`` = {"server", "tool", "builtin"}: set on every MCP
# tool the toolchain exposes, so code that only holds the tool can decide by identity.
ORIGIN_METADATA_KEY = "sparky_origin"

# The built-in tools the researcher sub-agent may use: (server, original tool name).
RESEARCHER_TOOL_IDENTITIES = frozenset({("fetch", "fetch"), ("duckduckgo", "search")})


def tool_origin(tool: object) -> Optional[Mapping[str, object]]:
    """The identity recorded on an MCP tool by the toolchain (looks through wrappers)."""
    inner = getattr(tool, "original_tool", None) or tool
    meta = getattr(inner, "metadata", None)
    origin = meta.get(ORIGIN_METADATA_KEY) if isinstance(meta, dict) else None
    return origin if isinstance(origin, dict) else None


def is_researcher_tool(tool: object) -> bool:
    """True for the built-in fetch / web search tools only, by (server, tool) identity.

    A user-added server's tool never qualifies, whatever it is called. A tool without a
    recorded origin (not from the MCP toolchain) qualifies only under the exact names
    ``fetch`` / ``web_search``, which no user-added server can take (see the module doc)
    unless the built-in server is down.
    """
    origin = tool_origin(tool)
    if origin is not None:
        return bool(origin.get("builtin")) and (
            origin.get("server"), origin.get("tool")
        ) in RESEARCHER_TOOL_IDENTITIES
    return getattr(tool, "name", None) in ("fetch", "web_search")


# Built-in servers whose own tool name is too vague on its own: (server, tool) -> name.
BUILTIN_ALIASES: Dict[Tuple[str, str], str] = {
    ("duckduckgo", "search"): "web_search",
}

# Names that gates treat as allowed. A user-added server may not take them even prefixed.
_FALLBACK_GIT_READ_ONLY = frozenset(
    {"git_status", "git_diff_unstaged", "git_diff_staged", "git_diff", "git_log",
     "git_show", "git_branch", "git_remote"}
)


def in_process_tool_names() -> frozenset:
    """Names of Sparky's own in-process tools (memory and scheduling)."""
    names: Set[str] = {"search_knowledge", "get_knowledge_node", "remember", "forget_memory",
                   "note_finding", "reflect", "list_self_model", "link_views",
                   "outside_view", "grounding_report", "search_documents", "save_document",
                   "search_chats", "read_chat"}
    names |= {"save_plan", "update_plan_text", "note_plan_step", "list_documents", "get_document", "delete_document",
              "note_team_knowledge", "update_team_knowledge", "delete_team_knowledge"}
    names.add("draft_skill")
    names |= {"list_schedules", "create_schedule", "update_schedule", "delete_schedule",
              "run_schedule_now"}
    try:  # the live constants, so a new in-process tool is reserved automatically
        from knowledge_graph.recall import KNOWLEDGE_TOOL_NAMES, MEMORY_CONTROL_TOOL_NAMES

        names |= set(KNOWLEDGE_TOOL_NAMES) | set(MEMORY_CONTROL_TOOL_NAMES)
        from services.schedule_tools import SCHEDULE_TOOL_NAMES

        names |= set(SCHEDULE_TOOL_NAMES)
    except Exception:  # pragma: no cover - import problems must not drop the floor above
        pass
    return frozenset(names)


def gate_trusted_names() -> frozenset:
    """Names some gate treats as allowed without asking (git read-only tools)."""
    try:
        from .agent_runtime import GIT_READ_ONLY_TOOLS

        return frozenset(GIT_READ_ONLY_TOOLS) | _FALLBACK_GIT_READ_ONLY
    except Exception:  # pragma: no cover
        return _FALLBACK_GIT_READ_ONLY


def reserved_names() -> frozenset:
    return STOCK_TOOL_NAMES | in_process_tool_names()


def bare_name(server: str, tool: str, *, builtin: bool = True) -> str:
    """The name a tool would get with no collision."""
    return BUILTIN_ALIASES.get((server, tool), tool) if builtin else tool


def prefixed_name(server: str, tool: str) -> str:
    """``<server>_<tool>``, but never ``git_git_status``: the prefix is dropped when the
    tool name already starts with the server name."""
    s = re.sub(r"[^A-Za-z0-9_-]", "_", server or "")
    return tool if (s and tool.startswith(s + "_")) else f"{s}_{tool}"


def assign_tool_names(
    servers: Mapping[str, Iterable[str]],
    builtin: Iterable[str],
    *,
    reserved: Optional[Iterable[str]] = None,
    user_forbidden: Optional[Iterable[str]] = None,
) -> Tuple[Dict[Tuple[str, str], str], List[Tuple[str, str]]]:
    """Map ``(server, original tool name)`` -> exposed name.

    ``servers``: server -> original tool names. ``builtin``: the system servers (the
    rest are user-added). Returns ``(mapping, skipped)``; a skipped ``(server, tool)``
    has no exposed name and must not be offered to the model.
    """
    taken: Set[str] = set(reserved_names() if reserved is None else reserved)
    forbidden_user = set(gate_trusted_names() if user_forbidden is None else user_forbidden)
    builtin_set = set(builtin)
    order = sorted(s for s in servers if s in builtin_set) + sorted(
        s for s in servers if s not in builtin_set
    )
    mapping: Dict[Tuple[str, str], str] = {}
    skipped: List[Tuple[str, str]] = []
    for server in order:
        is_builtin = server in builtin_set
        seen: Set[str] = set()
        for tool in sorted(set(servers[server])):
            if tool in seen:
                continue
            seen.add(tool)
            candidates = [bare_name(server, tool, builtin=is_builtin), prefixed_name(server, tool)]
            chosen = None
            for cand in candidates:
                if cand in taken or (not is_builtin and cand in forbidden_user):
                    continue
                chosen = cand
                break
            if chosen is None:
                logger.warning(
                    "Skipping MCP tool %r of server %r: its name collides with an "
                    "existing tool", tool, server,
                )
                skipped.append((server, tool))
                continue
            taken.add(chosen)
            mapping[(server, tool)] = chosen
    return mapping, skipped


@dataclass(frozen=True)
class ToolEntry:
    exposed: str
    server: str
    tool: str  # the name the server itself defines
    builtin: bool
    is_git: bool = False


@dataclass
class ToolRegistry:
    """exposed name -> (server, original tool name) for calling, gating, audit, labels."""

    entries: Dict[str, ToolEntry] = field(default_factory=dict)

    def add(self, entry: ToolEntry) -> None:
        self.entries[entry.exposed] = entry

    def get(self, exposed: str) -> Optional[ToolEntry]:
        return self.entries.get(exposed)

    def origins(self) -> Dict[str, tuple]:
        """``exposed -> (server, original name, is_git_server)`` (the gates' view)."""
        return {n: (e.server, e.tool, e.is_git) for n, e in self.entries.items()}


def live_tool_names(tools: Optional[Sequence[object]]) -> frozenset:
    """Every name a resumed approval may legitimately refer to right now."""
    names = {getattr(t, "name", None) for t in (tools or [])}
    return frozenset(n for n in names if n) | reserved_names()
