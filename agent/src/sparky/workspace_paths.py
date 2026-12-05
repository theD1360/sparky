"""One path language for the file tools and the git tools.

The file tools run on a Deep Agents backend with ``virtual_mode=True``: the workspace
root is ``/`` to the model. The git MCP server works with real paths and only accepts the
workspace repository (``/app``). This module translates what the model writes into the
form each tool needs, so ``/`` means the workspace everywhere:

* git: ``repo_path`` is optional; ``""``, ``.``, ``/``, a relative path, a virtual path
  (``/agent``) and the real path (``/app/agent``) all become a real path inside the
  workspace. Anything that resolves outside it (``..``, ``/etc``) is refused with a
  message that names the valid form. The same goes for absolute entries of ``files``.
* file tools: a path under the real workspace prefix (``/app/agent/x.py``) becomes the
  virtual path (``/agent/x.py``) when that real path is not itself a virtual path.

``WorkspacePathMiddleware`` applies this to the model's tool calls BEFORE the approval
gates and the permission rules see them, so a gate or a deny rule judges (and the
approval card shows) exactly what will run. The git tools also translate at call time
(``translate_git_args``), so a call that bypasses the middleware is still confined.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage

logger = logging.getLogger(__name__)

ROOT_NOTE = (
    "File and git tools share one root: `/` is the workspace; real `/app/...` paths are "
    "accepted and rewritten; paths outside the workspace are refused."
)

# Deep Agents file tools -> the arguments that hold a path.
FILE_TOOL_PATH_ARGS: Dict[str, tuple] = {
    "ls": ("path",),
    "read_file": ("file_path",),
    "write_file": ("file_path",),
    "edit_file": ("file_path",),
    "delete": ("file_path",),
    "glob": ("path",),
    "grep": ("path",),
}


REFUSED = "Refused path"


def is_refusal(message: object) -> bool:
    """A tool error that is a path refusal: it fails the same way every time."""
    return str(message or "").lstrip().startswith(REFUSED)


class PathRefused(ValueError):
    """A path argument that must not reach the tool; the text tells the model why."""


def workspace_real_root() -> str:
    from .agent_runtime import workspace_root

    return os.path.realpath(workspace_root())


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _is_real_form(value: str, root: str) -> bool:
    return value == root or value.startswith(root.rstrip(os.sep) + "/")


def _refusal(value: Any, root: str, why: str) -> PathRefused:
    return PathRefused(
        f"{REFUSED} {str(value)[:200]!r}: {why}. File and git tools share one root: '/' is the "
        f"workspace (the real path {root}). Use '/' or omit repo_path for the workspace "
        "repository, or a path inside it such as 'agent' or '/agent'."
    )


def git_repo_path(value: Any, root: Optional[str] = None) -> str:
    """The real directory a git tool should use for ``repo_path`` (see module doc)."""
    root = root or workspace_real_root()
    if value is None or (isinstance(value, str) and value.strip() in ("", ".", "/")):
        return root
    if not isinstance(value, str):
        raise _refusal(value, root, "repo_path must be a string")
    v = value.strip()
    if "\x00" in v:
        raise _refusal(value, root, "it contains a NUL character")
    if _is_real_form(v, root):
        candidate = v
    elif v.startswith("/"):
        candidate = root.rstrip("/") + v  # virtual path: "/" is the workspace
    else:
        candidate = os.path.join(root, v)
    resolved = os.path.realpath(candidate)
    if not _inside(resolved, root):
        raise _refusal(value, root, "it resolves outside the workspace")
    if not os.path.isdir(resolved):
        raise _refusal(value, root, "no such directory in the workspace")
    return resolved


def git_file_path(value: Any, root: Optional[str] = None) -> Any:
    """A ``files`` entry of ``git_add``: relative entries stay as they are (the repository
    root is the base) but may not climb out; absolute ones are mapped into the workspace."""
    if not isinstance(value, str):
        return value
    root = root or workspace_real_root()
    v = value.strip()
    if v in ("", "."):
        return value
    if v[0] in "-:":
        raise _refusal(value, root, "a file name may not start with '-' or ':' (option / pathspec syntax)")
    if v.startswith("/"):
        candidate = v if _is_real_form(v, root) else root.rstrip("/") + v
    else:
        candidate = os.path.join(root, v)
    resolved = os.path.realpath(candidate)
    if not _inside(resolved, root):
        raise _refusal(value, root, "it resolves outside the workspace")
    return resolved if v.startswith("/") else value


def translate_git_args(
    args: Mapping[str, Any], root: Optional[str] = None, *, fill_repo: bool = True
) -> Dict[str, Any]:
    """Arguments of a git tool with every filesystem path made real (may raise
    ``PathRefused``). ``repo_path`` is filled with the workspace when missing."""
    root = root or workspace_real_root()
    out = dict(args)
    if "repo_path" in out or fill_repo:
        out = {"repo_path": git_repo_path(out.get("repo_path"), root), **{k: v for k, v in out.items() if k != "repo_path"}}
    files = out.get("files")
    if isinstance(files, list):
        out["files"] = [git_file_path(f, root) for f in files]
    return out


def to_virtual_path(value: Any, root: Optional[str] = None) -> Any:
    """``/app/agent/x`` -> ``/agent/x`` for the file tools; any other value unchanged.

    Not applied when the path already names something under the workspace as a virtual
    path (a real ``/app/app`` directory keeps ``/app/...`` meaning what it says)."""
    if not isinstance(value, str):
        return value
    root = root or workspace_real_root()
    for prefix in {root, root.rstrip("/")}:
        if value == prefix or value.startswith(prefix + "/"):
            if os.path.exists(os.path.join(root, value.lstrip("/"))):
                return value
            rest = value[len(prefix):]
            return rest or "/"
    return value


def translate_file_args(name: str, args: Mapping[str, Any], root: Optional[str] = None) -> Dict[str, Any]:
    out = dict(args)
    for key in FILE_TOOL_PATH_ARGS.get(name, ()):
        if key in out:
            out[key] = to_virtual_path(out[key], root)
    return out


def _accepts(tools: Mapping[str, Any], name: str, key: str) -> bool:
    schema = getattr(tools.get(name), "args_schema", None)
    props = schema.get("properties") if isinstance(schema, dict) else None
    return True if props is None else key in props


class WorkspacePathMiddleware(AgentMiddleware):
    """Translate the paths of the model's file and git tool calls (see module doc).

    Runs in ``wrap_model_call``, i.e. before the human-in-the-loop gate and the file
    permission checks. A git call that cannot be translated is left as written; the git
    tool itself refuses it with the clear message.
    """

    def __init__(self, tools: Optional[List[Any]] = None):
        super().__init__()
        self._tools = {getattr(t, "name", None): t for t in (tools or [])}

    def _fix_call(self, call: Dict[str, Any]) -> Dict[str, Any]:
        from .langchain_toolchain import mcp_tool_origins

        name = call.get("name") or ""
        args = call.get("args") or {}
        if not isinstance(args, dict):
            return call
        try:
            if name in FILE_TOOL_PATH_ARGS:
                new = translate_file_args(name, args)
            elif (mcp_tool_origins().get(name) or (None, None, False))[2]:
                new = translate_git_args(
                    args, fill_repo=_accepts(self._tools, name, "repo_path")
                )
            else:
                return call
        except PathRefused:
            return call
        return call if new == args else {**call, "args": new}

    def _fix_response(self, response: Any) -> Any:
        messages = getattr(response, "result", None)
        if not isinstance(messages, list):
            return response
        fixed: List[Any] = []
        for msg in messages:
            if isinstance(msg, AIMessage) and msg.tool_calls:
                calls = [self._fix_call(c) for c in msg.tool_calls]
                if calls != list(msg.tool_calls):
                    msg = msg.model_copy(update={"tool_calls": calls})
            fixed.append(msg)
        response.result = fixed
        return response

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        return self._fix_response(handler(request))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        return self._fix_response(await handler(request))
