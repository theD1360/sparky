"""CompileGraph command handler: checkpoint -> knowledge graph."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict

from command_bus import Handler

from commands.commands import CompileGraphCommand

logger = logging.getLogger(__name__)


async def _get_connected_db_manager():
    """Return the shared DatabaseManager, connecting it if needed."""
    from database.database import get_database_manager

    db_url = os.getenv("SPARKY_DB_URL")
    if not db_url:
        raise RuntimeError("SPARKY_DB_URL environment variable is required")
    db_manager = get_database_manager(db_url=db_url)
    if db_manager.engine is None:
        await db_manager.connect()
    return db_manager


class CompileGraphHandler(Handler):
    """Compile one checkpoint. Never raises: the worker does not retry."""

    async def process(self, message: CompileGraphCommand) -> Dict[str, Any]:
        try:
            from knowledge_graph.compiler import GraphCompiler
            from knowledge_graph.store import KGStore

            db_manager = await _get_connected_db_manager()
            compiler = GraphCompiler(KGStore(db_manager))
            return await compiler.compile(
                message.thread_id,
                message.checkpoint_id,
                mode=message.mode,
                user_id=message.user_id,
            )
        except Exception as e:
            logger.error(
                "CompileGraph failed for thread=%s checkpoint=%s: %s",
                message.thread_id,
                message.checkpoint_id,
                e,
                exc_info=True,
            )
            return {"status": "failed", "error": str(e)}
