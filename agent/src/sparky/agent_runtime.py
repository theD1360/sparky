"""Deep Agents runtime wiring: workspace backend, permissions and call limits.

Everything here is a thin configuration layer over standard facilities:

* ``deepagents.backends`` (``LocalShellBackend`` / ``FilesystemBackend`` /
  ``StateBackend`` / ``CompositeBackend``) decide what the built-in ``ls``,
  ``read_file``, ``write_file``, ``edit_file``, ``glob``, ``grep`` and ``execute``
  tools operate on.
* ``create_deep_agent(permissions=...)`` takes the ``FilesystemPermission`` rules.
* ``langchain.agents.middleware`` provides the tool/model call limits.

Environment variables (all optional):

``SPARKY_WORKSPACE``
    Root of the real workspace (default ``/app``).
``SPARKY_AGENT_BACKEND``
    ``shell`` (default): file tools plus ``execute`` on the real workspace.
    ``filesystem``: file tools only (no ``execute``) on the real workspace.
    ``state``: Deep Agents' default virtual in-state file system (no real files).
``SPARKY_EXECUTE_TIMEOUT``
    Default ``execute`` timeout in seconds (default 120).
``SPARKY_EXECUTE_MAX_OUTPUT_BYTES``
    Output captured per ``execute`` call (default 100000).
``SPARKY_MAX_TOOL_CALLS`` / ``SPARKY_MAX_MODEL_CALLS``
    Per-run limits of the main agent (defaults 200 / 150). ``0`` disables a limit.
``SPARKY_SCHED_MAX_MODEL_CALLS``
    Model-call limit of an unattended scheduled run (default 60; ``0`` falls back to
    ``SPARKY_MAX_MODEL_CALLS``). Tool calls keep ``SPARKY_MAX_TOOL_CALLS``.
``SPARKY_SUBAGENT_MAX_TOOL_CALLS`` / ``SPARKY_SUBAGENT_MAX_MODEL_CALLS``
    Per-run limits of each sub-agent run (defaults 60 / 40).
``SPARKY_APPROVE_SHELL``
    ``true`` (default): interactive shell-mode turns pause for the user's approval before
    every ``execute`` call (Deep Agents / LangChain human-in-the-loop). ``false`` runs
    commands without asking.
``SPARKY_APPROVAL_TTL_SECONDS``
    How long a pending approval waits before it is rejected as expired (default 600).

Besides ``execute``, git-server tools (except a read-only allow-set) and writes to
``SENSITIVE_WRITE_PATHS`` need approval too; see ``build_approval_gates``.
"""

import json
import logging
import os
import re
from typing import Any, Callable, Iterable, List, Optional

from deepagents.backends import (
    CompositeBackend,
    FilesystemBackend,
    LocalShellBackend,
    StateBackend,
)
from deepagents.middleware.filesystem import (
    FilesystemMiddleware,
    FilesystemPermission,
    _check_fs_permission,
    _resolve_real_path,
)
from langchain.agents.middleware import (
    InterruptOnConfig,
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)

logger = logging.getLogger(__name__)

BACKEND_ENV = "SPARKY_AGENT_BACKEND"
BACKEND_SHELL = "shell"
BACKEND_FILESYSTEM = "filesystem"
BACKEND_STATE = "state"
BACKEND_MODES = (BACKEND_SHELL, BACKEND_FILESYSTEM, BACKEND_STATE)

APPROVE_SHELL_ENV = "SPARKY_APPROVE_SHELL"
APPROVAL_TTL_ENV = "SPARKY_APPROVAL_TTL_SECONDS"
DEFAULT_APPROVAL_TTL_SECONDS = 600
EXECUTE_TOOL = "execute"
NO_APPROVER_MESSAGE = (
    "No approver available: shell commands, git changes, edits to sensitive files and "
    "deleting documents need approval in the web UI"
)
MAX_AUTO_REJECTS = 25

# Paths whose modification by the file tools needs the user's approval (the approval,
# permission and runtime code, prompts, build / deploy definitions, dependency manifests,
# schema migrations). Virtual paths: ``/`` is the workspace root. This is the ONE place
# the set is defined; ``build_permissions`` turns it into an ``interrupt`` rule. Paths
# that a ``deny`` rule already covers stay denied (deny is matched first).
SENSITIVE_WRITE_PATHS = (
    "/**/sparky/agent_runtime.py",
    "/**/sparky/providers/langchain_provider.py",
    "/**/sparky/agent_orchestrator.py",
    "/**/servers/chat/turns.py",
    "/**/servers/chat/mcp/**",
    "/**/services/url_guard.py",
    "/**/knowledge_graph/self_model.py",
    "/**/prompts/**",
    "/**/docker-compose*.yml",
    "/**/Dockerfile*",
    "/**/.github/**",
    "/**/mcp*.json",
    "/**/pyproject.toml",
    "/**/package.json",
    "/**/package-lock.json",
    "/**/yarn.lock",
    "/**/poetry.lock",
    "/**/uv.lock",
    "/**/requirements*.txt",
    "/**/migrations/**",
    # The approval UI, the tool loading, the chat server and the CLI, tests of the
    # approval gates, tool/editor hooks and build / lint entry points.
    "/**/web_ui/src/components/chat/ApprovalCard.js",
    "/**/web_ui/src/components/chat/approval.js",
    "/**/tests/**/test_approval*.py",
    "/**/sparky/langchain_toolchain.py",
    "/**/sparky/mcp_toolkit.py",
    "/**/sparky/skills/**",  # what skills the agent may read, and that it cannot write them
    "/**/servers/chat/chat_server.py",
    "/**/.claude/**",
    "/**/Makefile",
    "/**/.pre-commit-config.yaml",
    "/**/agent/src/cli/**",
)

# Git MCP server: default deny. Every tool whose name starts with ``git_`` (the server's
# own tool names, exposed as they are: ``git_status``, never ``git_git_status``) needs approval
# unless it is in this allow-set of read-only tools (status, diffs, log, show, branch
# and remote listing). A tool added later is gated automatically.
GIT_TOOL_PREFIX = "git_"
GIT_READ_ONLY_TOOLS = frozenset(
    {
        "git_status",
        "git_diff_unstaged",
        "git_diff_staged",
        "git_diff",
        "git_log",
        "git_show",
        "git_branch",  # lists branches only
        "git_remote",  # lists remotes only
    }
)
FILE_GATED_TOOLS = ("write_file", "edit_file", "delete")
DESCRIPTION_FIELD_LIMIT = 4000

DEFAULT_WORKSPACE = "/app"
DEFAULT_EXECUTE_TIMEOUT = 120
DEFAULT_EXECUTE_MAX_OUTPUT_BYTES = 100_000

DEFAULT_MAX_TOOL_CALLS = 200
DEFAULT_MAX_MODEL_CALLS = 150
DEFAULT_SCHED_MAX_MODEL_CALLS = 60
DEFAULT_SUBAGENT_MAX_TOOL_CALLS = 60
DEFAULT_SUBAGENT_MAX_MODEL_CALLS = 40

# Deep Agents' own scratch areas (evicted large tool results, summarised history,
# binary blobs). They stay in checkpointed state instead of landing in the
# workspace as stray files.
_ARTIFACT_ROUTES = ("/large_tool_results/", "/conversation_history/", "/blobs/")

# Environment handed to ``execute`` commands: enough to run tools, none of the
# server's secrets (database URL, JWT key, API keys).
_EXECUTE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "USER", "PYTHONPATH")


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Ignoring non-integer %s=%r (using %d)", name, raw, default)
        return default


def workspace_root() -> str:
    """Real workspace the file tools and ``execute`` operate on."""
    return (os.getenv("SPARKY_WORKSPACE") or "").strip() or DEFAULT_WORKSPACE


def agent_backend_mode() -> str:
    """Configured backend mode (``shell`` | ``filesystem`` | ``state``)."""
    mode = (os.getenv(BACKEND_ENV) or BACKEND_SHELL).strip().lower()
    if mode not in BACKEND_MODES:
        logger.warning(
            "Unknown %s=%r (expected one of %s); using %r",
            BACKEND_ENV,
            mode,
            ", ".join(BACKEND_MODES),
            BACKEND_SHELL,
        )
        return BACKEND_SHELL
    return mode


def effective_backend_mode(mode: Optional[str], unattended: bool = False) -> str:
    """The backend an agent really gets: an unattended run never gets ``shell``.

    Nobody can approve an ``execute`` call in an unattended run (a scheduled task), so
    a ``shell`` request is replaced by ``filesystem`` (file tools, no ``execute``).
    """
    mode = mode or agent_backend_mode()
    if unattended and mode == BACKEND_SHELL:
        logger.warning(
            "Unattended run asked for the %s backend (no one can approve commands); "
            "using %s (no execute)",
            BACKEND_SHELL,
            BACKEND_FILESYSTEM,
        )
        return BACKEND_FILESYSTEM
    return mode


def build_backend(mode: Optional[str] = None) -> Optional[Any]:
    """Backend for ``create_deep_agent`` (``None`` = Deep Agents' state backend).

    File tools use ``virtual_mode=True``: paths are resolved under the workspace
    root and ``..`` / ``~`` are rejected. ``execute`` is NOT confined by that
    (it runs ``/bin/sh -c`` in the workspace as the server's user).
    """
    mode = mode or agent_backend_mode()
    if mode == BACKEND_STATE:
        # Virtual in-state files, plus the read-only skill routes.
        return CompositeBackend(default=StateBackend(), routes=_skill_routes())
    root = workspace_root()
    if mode == BACKEND_SHELL:
        default: Any = LocalShellBackend(
            root_dir=root,
            virtual_mode=True,
            timeout=max(1, _int_env("SPARKY_EXECUTE_TIMEOUT", DEFAULT_EXECUTE_TIMEOUT)),
            max_output_bytes=max(
                1,
                _int_env(
                    "SPARKY_EXECUTE_MAX_OUTPUT_BYTES", DEFAULT_EXECUTE_MAX_OUTPUT_BYTES
                ),
            ),
            env={k: os.environ[k] for k in _EXECUTE_ENV_KEYS if k in os.environ},
            inherit_env=False,
        )
    else:
        default = FilesystemBackend(root_dir=root, virtual_mode=True)
    # Route everything to the real workspace except Deep Agents' scratch areas.
    # The catch-all "/" route is also what lets FilesystemPermission rules be
    # used together with `execute` (see build_permissions).
    routes: dict[str, Any] = {prefix: StateBackend() for prefix in _ARTIFACT_ROUTES}
    routes.update(_skill_routes())  # /skills/built-in|server|team|user/: read-only
    routes["/"] = default
    return CompositeBackend(default=default, routes=routes)


def _skill_routes() -> dict[str, Any]:
    """The read-only skill routes (see ``sparky.skills.wiring``)."""
    from sparky.skills.wiring import skill_routes

    return skill_routes()


def _ci(pattern: str) -> str:
    """Case-insensitive form of a glob: every ASCII letter becomes ``[xX]``.

    ``FilesystemPermission`` matches with a fixed, case-sensitive ``wcmatch`` call and
    has no case option, but the workspace may sit on a case-insensitive mount (a Docker
    bind mount from macOS / Windows), where ``/.ENV`` and ``/agent/PROMPTS/x`` are the
    real files. Folding the patterns (always on, no filesystem detection) keeps every
    lower-case match as it was and also covers all other casings. Wildcards and
    separators are untouched; patterns with their own classes / braces are refused so
    that nothing is folded wrongly.
    """
    if any(c in pattern for c in "[]{}\\"):
        raise ValueError(f"cannot fold a pattern with classes, braces or escapes: {pattern!r}")
    return "".join(
        f"[{c.lower()}{c.upper()}]" if c.isascii() and c.isalpha() else c for c in pattern
    )


def _rule(operations: List[str], paths: Iterable[str], mode: str) -> FilesystemPermission:
    return FilesystemPermission(
        operations=operations,  # type: ignore[arg-type]
        paths=[_ci(p) for p in paths],
        mode=mode,  # type: ignore[arg-type]
    )


def build_permissions(mode: Optional[str] = None) -> Optional[List[FilesystemPermission]]:
    """Rules protecting secrets and state from the file tools (first match wins).

    Paths are virtual: ``/`` is the workspace root. Rules cover ``write_file``,
    ``edit_file``, ``delete`` (write) and ``read_file``/``ls``/``glob``/``grep``
    (read) of the matching files. They do NOT cover ``execute``: an approved shell
    command is unconfined.
    """
    mode = mode or agent_backend_mode()
    skills = _skill_write_deny()
    if mode == BACKEND_STATE:
        return [skills]  # virtual files only: just keep skills read-only
    return [
        # Skills are guidance the user reviewed: the agent cannot edit one and have it
        # apply on the next run (first rule: nothing below can allow it).
        skills,
        # Secrets: not readable, not writable (the example file stays readable).
        _rule(["read"], ["/**/.env.example"], "allow"),
        _rule(["read", "write"], ["/**/.env", "/**/.env.*", "/**/mcp.json"], "deny"),
        _rule(["write"], ["/**/.env*"], "deny"),
        # Version control internals.
        _rule(["write"], ["/**/.git", "/**/.git/**"], "deny"),
        # The agent's own safety code and the build / deploy definitions: a file tool
        # must not be able to turn the approval gate off or change what gets built.
        _rule(["write"], [
                "/**/sparky/agent_runtime.py",
                "/**/servers/chat/turns.py",
                "/**/servers/chat/mcp/**",
                "/**/Dockerfile*",
                "/**/docker-compose*.yml",
                "/**/.github/**",
                "/**/pyproject.toml",
                "/**/web_ui/package.json",
                "/**/package-lock.json",
                "/**/yarn.lock",
                "/**/poetry.lock",
                "/**/uv.lock",
            ], "deny"),
        # Database schema and state.
        _rule(["write"], [
                "/**/migrations/**",
                "/**/alembic.ini",
                "/**/*.sql",
                "/**/*.db",
                "/**/*.sqlite",
                "/**/*.sqlite3",
            ], "deny"),
        # Everything else in the sensitive set: allowed only with the user's approval
        # (Deep Agents turns an ``interrupt`` rule into a human-in-the-loop pause; it
        # must stay after the deny rules, the first match wins).
        _rule(["write"], list(SENSITIVE_WRITE_PATHS), "interrupt"),
    ]


def _skill_write_deny() -> FilesystemPermission:
    """Deny rule: no file tool writes under ``/skills/`` or to the skill folders on disk."""
    from sparky.skills.wiring import skill_write_deny_paths

    paths = []
    for p in skill_write_deny_paths(workspace_root()):
        try:
            _ci(p)
        except ValueError:  # a folder name with glob characters cannot be folded
            logger.warning("Not adding a deny rule for the skill path %r", p)
            continue
        paths.append(p)
    return _rule(["write"], paths, "deny")


def _limit(value: int) -> Optional[int]:
    return value if value > 0 else None


def build_call_limits(*, subagent: bool = False, unattended: bool = False) -> List[Any]:
    """Tool/model call limits that end the run with a final message when hit.

    ``exit_behavior="end"`` stops the run cleanly with an explanatory AI message
    instead of raising, so the user sees why the answer stopped.
    """
    if subagent:
        tool_limit = _int_env(
            "SPARKY_SUBAGENT_MAX_TOOL_CALLS", DEFAULT_SUBAGENT_MAX_TOOL_CALLS
        )
        model_limit = _int_env(
            "SPARKY_SUBAGENT_MAX_MODEL_CALLS", DEFAULT_SUBAGENT_MAX_MODEL_CALLS
        )
    else:
        tool_limit = _int_env("SPARKY_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS)
        model_limit = _int_env("SPARKY_MAX_MODEL_CALLS", DEFAULT_MAX_MODEL_CALLS)
        if unattended:
            sched = _int_env("SPARKY_SCHED_MAX_MODEL_CALLS", DEFAULT_SCHED_MAX_MODEL_CALLS)
            if sched > 0:
                model_limit = min(model_limit, sched) if model_limit > 0 else sched
    middleware: List[Any] = []
    if _limit(tool_limit):
        middleware.append(ToolCallLimitMiddleware(run_limit=tool_limit, exit_behavior="end"))
    if _limit(model_limit):
        middleware.append(ModelCallLimitMiddleware(run_limit=model_limit, exit_behavior="end"))
    return middleware


def read_only_subagent_middleware() -> List[Any]:
    """Middleware for sub-agents that read untrusted content.

    Replaces the sub-agent's default filesystem middleware with one bound to a
    throw-away in-state backend that only exposes ``read_file`` (needed to page
    evicted large tool results): no ``execute``, no writes, no workspace.
    """
    return [
        FilesystemMiddleware(backend=StateBackend(), tools=["read_file"]),
        *build_call_limits(subagent=True),
    ]


def approve_shell_enabled() -> bool:
    """``SPARKY_APPROVE_SHELL`` (default true): ask before running shell commands."""
    raw = (os.getenv(APPROVE_SHELL_ENV) or "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def approval_ttl_seconds() -> int:
    """Seconds a pending approval stays valid (``SPARKY_APPROVAL_TTL_SECONDS``)."""
    return max(1, _int_env(APPROVAL_TTL_ENV, DEFAULT_APPROVAL_TTL_SECONDS))


def _execute_description(tool_call: Any, state: Any, runtime: Any) -> str:
    """Text shown with the approval request: the complete command, never shortened."""
    command = (tool_call.get("args") or {}).get("command")
    return f"Run shell command:\n{command}" if command is not None else "Run a shell command"


def build_interrupt_on(
    mode: Optional[str] = None, unattended: bool = False
) -> Optional[dict]:
    """``interrupt_on`` for ``create_deep_agent``: pause before ``execute``.

    Only interactive shell-mode agents are gated (an unattended run has nobody to ask
    and no ``execute``; the other backend modes have no ``execute``). Declarative
    sub-agents inherit the top-level setting, so their ``execute`` calls pause too.
    The only decisions offered are approve and reject.
    """
    if unattended or not approve_shell_enabled():
        return None
    if (mode or agent_backend_mode()) != BACKEND_SHELL:
        return None
    return {
        EXECUTE_TOOL: InterruptOnConfig(
            allowed_decisions=["approve", "reject"],
            description=_execute_description,
        )
    }


# -- approval gates for git and sensitive file writes ---------------------------------


_GIT_NAME_RE = re.compile(r"(^|_)git_")


def _origin_of(name: str, origins: Optional[dict]) -> Optional[tuple]:
    entry = (origins or {}).get(name)
    return entry if entry else None


def _is_git_tool(name: str, origins: Optional[dict] = None) -> bool:
    """A tool of the git server.

    Known from the toolchain (``origins``: tool name -> (server, raw tool name, is
    git server)), whatever the server is called in ``mcp.json`` and whether or not the
    tool names carry a server prefix. As a fallback that fails closed, any tool whose
    name has a ``git_`` word at its start or after an underscore also counts. A
    non-git tool such as ``digit_sum`` (``git_`` in the middle of a word) is not
    caught; ``my_git_helper`` is (gated, unless read-only), which is acceptable.
    """
    origin = _origin_of(name, origins)
    if origin and origin[2]:
        return True
    return bool(_GIT_NAME_RE.search(name))


def _is_git_read_only(name: str, origins: Optional[dict] = None) -> bool:
    origin = _origin_of(name, origins)
    if origin:
        # Decided by identity: only a tool of the git server, by the name the git
        # server itself defines. A same-named tool of any other server is never trusted.
        return bool(origin[2]) and origin[1] in GIT_READ_ONLY_TOOLS
    # No origin known: only the exact git tool name is trusted as read-only (a
    # user-added server can never be exposed under it, see ``sparky.tool_names``);
    # anything else, including the retired ``git_git_status`` form, is gated.
    return name in GIT_READ_ONLY_TOOLS


def git_gated_tool_names(
    tool_names: Iterable[str], origins: Optional[dict] = None
) -> List[str]:
    """Every git-server tool of the live tool list that is not read-only (sorted)."""
    return sorted(
        {
            n
            for n in tool_names
            if _is_git_tool(n, origins) and not _is_git_read_only(n, origins)
        }
    )


def _clip(value: Any, limit: int = DESCRIPTION_FIELD_LIMIT) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n[... truncated: {len(text) - limit} more characters not shown]"


def _git_description(tool_call: Any, state: Any, runtime: Any) -> str:
    """Approval text for a git tool: its name and every argument, in full."""
    args = tool_call.get("args") or {}
    return (
        f"Git change: {tool_call.get('name')}\n"
        f"Arguments:\n{json.dumps(args, indent=2, default=str, ensure_ascii=False)}"
    )


def _file_description_factory(backend: Any) -> Callable[[Any, Any, Any], str]:
    def describe(tool_call: Any, state: Any, runtime: Any) -> str:
        name = tool_call.get("name")
        args = tool_call.get("args") or {}
        path = args.get("file_path")
        lines = [f"{name} on a sensitive path: {path}"]
        try:
            from deepagents.backends.utils import validate_path

            real = _resolve_real_path(backend, validate_path(str(path)))
            if real != validate_path(str(path)):
                lines.append(f"Resolves to: {real}")
        except Exception:
            pass
        if name == "write_file":
            lines.append(f"Content to write:\n{_clip(args.get('content', ''))}")
        elif name == "edit_file":
            lines.append(f"Replace:\n{_clip(args.get('old_string', ''))}")
            lines.append(f"With:\n{_clip(args.get('new_string', ''))}")
            if args.get("replace_all"):
                lines.append("replace_all: true")
        else:
            extra = {k: v for k, v in args.items() if k != "file_path"}
            if extra:
                lines.append(f"Arguments: {_clip(extra)}")
        return "\n".join(lines)

    return describe


class ApprovalGateError(RuntimeError):
    """The approval gates cannot be built; the agent must not run ungated."""


def _file_gates(mode: str) -> dict:
    """Interrupt configs for the file tools, from the ``interrupt`` permission rule.

    The ``when`` predicates are Deep Agents' own (``..``, absolute paths and symlinks
    are normalised and resolved against the workspace; a ``deny`` match wins and never
    prompts). Only the decisions and the description are replaced: approve / reject,
    and a card that shows the path and the change.
    """
    rules = build_permissions(mode)
    if not rules or not any(r.mode == "interrupt" for r in rules):
        return {}
    from deepagents.middleware._fs_interrupt import _build_interrupt_on_from_permissions

    backend = build_backend(mode)
    stock = _build_interrupt_on_from_permissions(rules, backend)
    gates: dict = {}
    missing = [n for n in FILE_GATED_TOOLS if n not in stock]
    if missing:
        raise ApprovalGateError(
            "Approval gates for file tools cannot be built: Deep Agents' interrupt "
            f"mapping has no entry for {missing}; refusing to run those tools ungated "
            "(check the deepagents version)"
        )
    for name in FILE_GATED_TOOLS:
        base = stock[name]
        when = base["when"]
        if name == "delete":
            # ``delete`` is a bulk-scope tool: Deep Agents asks for any delete under a
            # wildcard rule. A delete of a path that a deny rule covers is not asked
            # (the tool refuses it), so a deny never becomes an approvable action.
            inner = when

            def when(req: Any, _inner: Callable = inner) -> bool:  # noqa: F811
                path = (req.tool_call.get("args") or {}).get("file_path")
                if isinstance(path, str):
                    from deepagents.backends.utils import validate_path

                    try:
                        if _check_fs_permission(rules, "write", validate_path(path)) == "deny":
                            return False
                    except ValueError:
                        return False
                return _inner(req)

        gates[name] = InterruptOnConfig(
            allowed_decisions=["approve", "reject"],
            description=_file_description_factory(backend),
            when=when,
        )
    uncovered = [n for n in FILE_GATED_TOOLS if n not in gates]
    if uncovered:  # defensive: the loop above covers all of them
        raise ApprovalGateError(f"file tools left ungated: {uncovered}")
    return gates


def verify_approval_gates(mode: Optional[str] = None) -> None:
    """Startup check: building the file gates must succeed for every backend mode.

    Raises ``ApprovalGateError`` when the installed Deep Agents cannot produce a gate
    for each of ``FILE_GATED_TOOLS``. Called when the server / worker toolchain is
    created, so a bad upgrade shows up at once instead of at the first turn.
    """
    for m in [mode] if mode else (BACKEND_SHELL, BACKEND_FILESYSTEM):
        _file_gates(m)


def _document_gate_name() -> str:
    from knowledge_graph.document_tools import DELETE_DOCUMENT_TOOL

    return DELETE_DOCUMENT_TOOL


def _document_gates() -> dict:
    """The approval gate of ``delete_document``: always asked, with a card that shows the
    document, its kind and collection and the reason (``document_tools.approval_description``).

    A run that can never be approved (unattended, MCP-sourced, research, delegate chat) is not
    asked: the tool refuses there by itself (``document_tools.delete_document_text``), so the
    pause only happens where the user can answer it. The predicate and the tool read the same
    per-turn facts (``recall.document_delete_allowed``)."""
    from knowledge_graph.document_tools import DELETE_DOCUMENT_TOOL, approval_description
    from knowledge_graph.recall import document_delete_allowed

    def when(req: Any) -> bool:
        return document_delete_allowed()

    return {
        DELETE_DOCUMENT_TOOL: InterruptOnConfig(
            allowed_decisions=["approve", "reject"],
            description=approval_description,
            when=when,
        )
    }


def _team_knowledge_gates() -> dict:
    """Approval gates of the team-knowledge write tools. A note is readable by the whole team,
    so every write is shown to the user first (the team, the note and, for an update, the change).
    Asked only where the user can answer, exactly like ``delete_document``."""
    from knowledge_graph.recall import document_delete_allowed
    from knowledge_graph.team_tools import TEAM_WRITE_TOOLS, approval_description

    return {
        name: InterruptOnConfig(
            allowed_decisions=["approve", "reject"],
            description=approval_description,
            when=lambda req: document_delete_allowed(),
        )
        for name in TEAM_WRITE_TOOLS
    }


def build_approval_gates(
    mode: Optional[str] = None,
    tool_names: Iterable[str] = (),
    origins: Optional[dict] = None,
) -> dict:
    """``interrupt_on`` entries that gate git changes and sensitive file writes.

    * every git-server tool except the read-only allow-set (computed from
      ``tool_names``, the live tool list);
    * ``write_file`` / ``edit_file`` / ``delete`` only when the target is in
      ``SENSITIVE_WRITE_PATHS``;
    * ``delete_document`` (the agent deleting one of the user's documents), when that tool is in
      the live list: always asked in a run the user can answer.
    Both apply to unattended and MCP-origin turns as well; with no approver the
    orchestrator auto-rejects them (see ``NO_APPROVER_MESSAGE``).
    """
    gates = _file_gates(mode or agent_backend_mode())
    names = list(tool_names)
    if origins is None:
        from sparky.langchain_toolchain import mcp_tool_origins

        origins = mcp_tool_origins()
    for name in git_gated_tool_names(names, origins):
        gates[name] = InterruptOnConfig(
            allowed_decisions=["approve", "reject"], description=_git_description
        )
    if _document_gate_name() in names:
        gates.update(_document_gates())
    from knowledge_graph.team_tools import TEAM_WRITE_TOOLS

    if any(n in names for n in TEAM_WRITE_TOOLS):
        gates.update({k: v for k, v in _team_knowledge_gates().items() if k in names})
    return gates


def build_all_interrupt_on(
    mode: Optional[str] = None,
    unattended: bool = False,
    tool_names: Iterable[str] = (),
) -> Optional[dict]:
    """The complete ``interrupt_on``: shell ``execute`` plus the git / file gates."""
    merged = {
        **(build_interrupt_on(mode, unattended) or {}),
        **build_approval_gates(mode, tool_names),
    }
    return merged or None
