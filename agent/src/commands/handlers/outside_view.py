"""OutsideView command handler: one blind review of a user's recent chats."""

from __future__ import annotations

import logging
from typing import Any, Dict

from command_bus import Handler

from commands.commands import OutsideViewCommand

logger = logging.getLogger(__name__)


class OutsideViewHandler(Handler):
    """Run the reviewer and store its observations. Never raises: the worker does not
    retry, and the owner can start another run."""

    async def process(self, message: OutsideViewCommand) -> Dict[str, Any]:
        try:
            from commands.handlers.compile_graph import _get_connected_db_manager
            from knowledge_graph.outside_view import run_outside_view
            from knowledge_graph.store import KGStore

            db_manager = await _get_connected_db_manager()
            report = await run_outside_view(KGStore(db_manager), message.user_id)
            report.pop("chat_ids", None)
            logger.info(
                "Outside view: status=%s run=%s chats=%s observations=%s dropped=%s excluded=%s",
                report.get("status"), report.get("run_id"), report.get("chats"),
                report.get("observations"), report.get("dropped"), report.get("excluded"),
            )
            return report
        except Exception as e:
            logger.error("OutsideView failed: %s", type(e).__name__, exc_info=True)
            return {"status": "failed", "error": type(e).__name__}
