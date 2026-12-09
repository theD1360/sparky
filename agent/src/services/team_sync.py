"""Make what a user can SEE and USE follow their team memberships.

Call after a member joins, leaves, is removed or a team is deleted (and after a team's MCP servers
change). Document visibility is computed from the current ``team_members`` rows at query time, so
the only caches to retire are the per-turn document catalog and the skills visibility cache; tools
are loaded into a toolchain, so the toolchain of every affected connected user is rebuilt.
Never raises.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable, Optional, Set

logger = logging.getLogger(__name__)

_tasks: Set["asyncio.Task"] = set()


def _connection_manager():
    try:
        from servers.chat.chat_server import _connection_manager as cm

        return cm
    except Exception:
        return None


def _spawn(coro) -> "asyncio.Task":
    task = asyncio.ensure_future(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def wait_for_reloads() -> None:
    """Wait for the tool reloads started so far (tests, shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def reload_tools(user_ids: Iterable[str]) -> None:
    """Rebuild the toolchains of those users who have one loaded, in the background (an MCP
    server can take seconds to answer; the request must not wait for it)."""
    ids = {u for u in user_ids if u}
    cm = _connection_manager()
    if not ids or cm is None:
        return
    _spawn(cm.reload_tools_if_loaded(ids))


async def membership_changed(
    team_id: Optional[str], user_ids: Iterable[str], *, reload: Optional[bool] = None
) -> None:
    """``user_ids`` joined or left ``team_id`` (or it was deleted). ``reload`` forces or skips
    the tool reload; by default it happens when the team has MCP servers."""
    ids = {u for u in user_ids if u}
    try:
        from knowledge_graph import document_catalog

        for uid in ids:
            await asyncio.to_thread(document_catalog.invalidate_catalog, uid)
        try:  # team notes shown on the cached brain map and the per-turn knowledge
            from knowledge_graph.brain import invalidate_brain_cache

            for uid in ids:
                await asyncio.to_thread(invalidate_brain_cache, uid)
        except Exception:
            logger.debug("brain cache not invalidated", exc_info=True)
        try:
            from sparky.skills.service import get_service

            svc = get_service()
            for uid in ids:
                svc.invalidate(uid)
        except Exception:
            logger.debug("skills cache not available", exc_info=True)
        if reload is None:
            from services import team_mcp

            reload = bool(team_id) and await team_mcp.count(team_id) > 0
        if reload:
            reload_tools(ids)
    except Exception:
        logger.warning("Could not refresh team-shared content for %s", team_id, exc_info=True)


async def delete_team_content(team_id: str) -> dict:
    """Remove what a team shares that lives outside the ``teams`` row's own cascade: its document
    collections, the documents and passages in them (whoever uploaded them) and the original
    files. Skills and MCP servers go with the team row (ON DELETE CASCADE). Returns
    ``{collections, documents}``; raises when the documents could not be removed, so the team is
    not deleted half-way."""
    from database.database import get_database_manager
    from knowledge_graph import document_files
    from knowledge_graph.store import KGStore

    gone = await KGStore(get_database_manager()).delete_team_collections(team_id)
    for f in (gone or {}).get("files", []):
        try:
            await asyncio.to_thread(document_files.delete_original, f["user_id"], f["doc_hash"])
        except Exception:
            logger.warning("could not delete an original file of team %s", team_id, exc_info=True)
    return {"collections": (gone or {}).get("collections", 0), "documents": (gone or {}).get("documents", 0)}
