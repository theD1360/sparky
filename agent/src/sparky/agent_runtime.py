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
"""

import logging
import os
from typing import Any, List, Optional

from deepagents.backends import (
    CompositeBackend,
    FilesystemBackend,
    LocalShellBackend,
    StateBackend,
)
from deepagents.middleware.filesystem import FilesystemMiddleware, FilesystemPermission
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)

logger = logging.getLogger(__name__)

BACKEND_ENV = "SPARKY_AGENT_BACKEND"
BACKEND_SHELL = "shell"
BACKEND_FILESYSTEM = "filesystem"
BACKEND_STATE = "state"
BACKEND_MODES = (BACKEND_SHELL, BACKEND_FILESYSTEM, BACKEND_STATE)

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


def build_backend(mode: Optional[str] = None) -> Optional[Any]:
    """Backend for ``create_deep_agent`` (``None`` = Deep Agents' state backend).

    File tools use ``virtual_mode=True``: paths are resolved under the workspace
    root and ``..`` / ``~`` are rejected. ``execute`` is NOT confined by that
    (it runs ``/bin/sh -c`` in the workspace as the server's user).
    """
    mode = mode or agent_backend_mode()
    if mode == BACKEND_STATE:
        return None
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
    routes["/"] = default
    return CompositeBackend(default=default, routes=routes)


def build_permissions(mode: Optional[str] = None) -> Optional[List[FilesystemPermission]]:
    """Rules protecting secrets and state from the file tools (first match wins).

    Paths are virtual: ``/`` is the workspace root. Rules cover ``write_file``,
    ``edit_file``, ``delete`` (write) and ``read_file``/``ls``/``glob``/``grep``
    (read) of the matching files. They do NOT cover ``execute``.
    """
    mode = mode or agent_backend_mode()
    if mode == BACKEND_STATE:
        return None  # virtual files only: nothing real to protect
    return [
        # Secrets: not readable, not writable (the example file stays readable).
        FilesystemPermission(
            operations=["read"], paths=["/**/.env.example"], mode="allow"
        ),
        FilesystemPermission(
            operations=["read", "write"],
            paths=["/**/.env", "/**/.env.*", "/**/mcp.json"],
            mode="deny",
        ),
        FilesystemPermission(
            operations=["write"], paths=["/**/.env*"], mode="deny"
        ),
        # Version control internals.
        FilesystemPermission(
            operations=["write"], paths=["/**/.git", "/**/.git/**"], mode="deny"
        ),
        # Database schema and state.
        FilesystemPermission(
            operations=["write"],
            paths=[
                "/**/migrations/**",
                "/**/alembic.ini",
                "/**/*.sql",
                "/**/*.db",
                "/**/*.sqlite",
                "/**/*.sqlite3",
            ],
            mode="deny",
        ),
    ]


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
