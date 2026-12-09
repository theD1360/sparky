"""How skills plug into the Deep Agents runtime (called from ``sparky.agent_runtime``).

* ``SKILL_SOURCES``: the four source paths handed to ``create_deep_agent(skills=...)``,
  in load order (a later source replaces an earlier skill of the same name).
* ``skill_routes()``: the four read-only routes of the ``CompositeBackend``.
* ``skill_write_deny_paths()``: virtual paths whose writes the permission rules refuse:
  every ``/skills/`` path, and the folders the built-in and server skills really live in
  (the workspace is the repository, so the file tools could otherwise reach them under
  their real names).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set

from deepagents.backends import FilesystemBackend

from .backends import SourceSkillsBackend, UserSkillsBackend, current_unattended, current_user_id
from .service import BUILT_IN, SERVER, TEAM, USER, builtin_skills_dir, get_service, server_skills_dir

logger = logging.getLogger(__name__)

SKILLS_ROOT = "/skills/"
SKILL_SOURCES: List[str] = [
    f"{SKILLS_ROOT}{BUILT_IN}/",
    f"{SKILLS_ROOT}{SERVER}/",
    f"{SKILLS_ROOT}{TEAM}/",
    f"{SKILLS_ROOT}{USER}/",
]


def _hidden_getter(source: str):
    async def hidden() -> Set[str]:
        try:
            return await get_service().hidden_names(source, current_user_id(), current_unattended())
        except Exception:  # a failing lookup must never break a turn
            logger.warning("Could not look up the hidden %s skills", source, exc_info=True)
            return set()

    return hidden


class _GuardedUserSkills(UserSkillsBackend):
    """``UserSkillsBackend`` over the shared service, never raising into the turn."""

    async def _files(self):  # type: ignore[override]
        try:
            return await super()._files()
        except Exception:
            logger.warning("Could not load the user's skills", exc_info=True)
            return {}


def skill_routes() -> Dict[str, Any]:
    """Backend routes for the three skill sources (all read-only)."""
    server_dir = server_skills_dir()

    async def excluded(user_id: str) -> Set[str]:
        return await get_service().hidden_names(USER, user_id, current_unattended())

    async def team_excluded(user_id: str) -> Set[str]:
        return await get_service().hidden_names(TEAM, user_id, current_unattended())

    return {
        f"{SKILLS_ROOT}{BUILT_IN}/": SourceSkillsBackend(
            FilesystemBackend(root_dir=str(builtin_skills_dir()), virtual_mode=True),
            _hidden_getter(BUILT_IN),
        ),
        f"{SKILLS_ROOT}{SERVER}/": SourceSkillsBackend(
            FilesystemBackend(root_dir=str(server_dir), virtual_mode=True),
            _hidden_getter(SERVER),
        ),
        f"{SKILLS_ROOT}{TEAM}/": _GuardedUserSkills(_LazyTeamStore(), excluded=team_excluded),
        f"{SKILLS_ROOT}{USER}/": _GuardedUserSkills(_LazyStore(), excluded=excluded),
    }


class _LazyStore:
    """The skill store of the shared service, resolved on first use (the database manager
    may not exist yet when the agent is built)."""

    async def load_enabled(self, user_id: str, **kw: Any):
        return await get_service().store.load_enabled(user_id, **kw)


class _LazyTeamStore:
    """The team skill store of the shared service: the enabled skills of the user's CURRENT teams
    (a team that comes first by name wins a name conflict)."""

    async def load_enabled(self, user_id: str, **kw: Any):
        store = get_service().team_store
        return await store.load_enabled(user_id, **kw) if store is not None else {}


def skill_write_deny_paths(workspace_root: Optional[str] = None) -> List[str]:
    """Virtual paths (``/`` = workspace) no file tool may write to."""
    paths = [f"{SKILLS_ROOT}**", "/skills"]
    paths.append("/**/agent/skills/**")
    # The default layout (workspace = repository root), always listed so the rules (and the
    # generated "How I work" sheet) do not depend on where this process runs; folders placed
    # elsewhere are added below from the real paths.
    paths += ["/agent/skills/**", "/agent/uploads/skills/server/**"]
    if workspace_root:
        import os

        root = os.path.realpath(workspace_root)
        for real in (builtin_skills_dir(), server_skills_dir()):
            try:
                rel = os.path.relpath(os.path.realpath(real), root)
            except ValueError:
                continue
            if rel == "." or rel.startswith(".."):
                continue  # the workspace itself, or outside it: nothing to deny
            paths.append("/" + rel.replace(os.sep, "/") + "/**")
    return list(dict.fromkeys(paths))
