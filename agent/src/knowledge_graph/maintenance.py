"""One-off maintenance of the knowledge graph (run through ``sparky db ...``)."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)


async def merge_persona_duplicates(
    store: KGStore,
    user_id: str,
    *,
    dry_run: bool = False,
    compiler: Optional[Any] = None,
) -> Dict[str, Any]:
    """Merge a user's persona nodes that share type, subject and normalised
    label into their oldest member, then invalidate the persona and brain
    caches. Idempotent: a second run finds nothing to merge.

    See ``KGStore.merge_persona_duplicates`` for what is merged and how. With
    ``dry_run`` nothing is written and no cache is touched.
    """
    report = await store.merge_persona_duplicates(user_id, dry_run=dry_run)
    if report["removed"] and not dry_run:
        if compiler is None:
            from knowledge_graph.compiler import GraphCompiler

            compiler = GraphCompiler(store)
        await compiler.persona_changed(user_id)
        # One-shot CLI loop: make sure the event reached Redis before it ends.
        from events.resource_events import flush_resource_events

        await flush_resource_events()
    return report
