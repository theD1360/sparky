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
            store = KGStore(db_manager)
            compiler = GraphCompiler(store)
            result = await compiler.compile(
                message.thread_id,
                message.checkpoint_id,
                mode=message.mode,
                user_id=message.user_id,
            )
            if result.get("status") == "compiled":
                await self._backfill_batch(store)
            # Events are published from this (worker) process to Redis, where the
            # chat server's subscriber fans them out to browsers; wait for them.
            from events.resource_events import flush_resource_events

            await flush_resource_events()
            return result
        except Exception as e:
            logger.error(
                "CompileGraph failed for thread=%s checkpoint=%s: %s",
                message.thread_id,
                message.checkpoint_id,
                e,
                exc_info=True,
            )
            await self._retry_later(message)
            return {"status": "failed", "error": str(e)}

    @staticmethod
    async def _retry_later(message: CompileGraphCommand) -> None:
        """Make sure a failed compile is picked up by a later idle sweep (bounded
        attempts). A marker the compiler already left is not counted twice."""
        try:
            import asyncio

            from commands import idle_compile
            from commands.bus_config import get_redis_client

            await asyncio.to_thread(
                idle_compile.schedule_retry,
                get_redis_client(),
                message.thread_id,
                message.user_id,
                message.checkpoint_id,
                message.mode,
            )
        except Exception:
            logger.warning("Could not schedule a compile retry", exc_info=True)

    @staticmethod
    async def _backfill_batch(store: Any) -> None:
        """One best-effort batch of embeddings for migrated legacy rows."""
        try:
            from knowledge_graph.backfill import backfill_embeddings

            counts = await backfill_embeddings(store)
            if counts["embedded"] or counts["failed"]:
                logger.info("Embedding backfill: %s", counts)
        except Exception:
            logger.warning("Embedding backfill batch failed", exc_info=True)
