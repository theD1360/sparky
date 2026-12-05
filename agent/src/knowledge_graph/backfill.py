"""Embed knowledge-graph nodes that were inserted without an embedding.

Migration 010 copies legacy rows into ``kg_nodes`` with ``embedding NULL``;
until they are embedded they are invisible to similarity search and to the
compiler's dedup. ``backfill_embeddings`` fills them in, a batch at a time. It
runs best-effort after each successful compile and from the CLI
(``sparky db backfill-embeddings``).

Caveat: a backfilled row can end up a near-duplicate of a node the compiler
inserted in the meantime (the compiler could not see the un-embedded row when
deduplicating). That is accepted; later compiles merge into whichever node
they match.

Persona anchor rows (``node_type = 'user'``) are never embedded.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from knowledge_graph.compiler import (
    Embedder,
    _default_embedder,
    _embed_timeout,
    vectors_valid,
)
from knowledge_graph.store import KGStore

logger = logging.getLogger(__name__)


async def _embed(embedder: Embedder, texts: List[str], dim: int) -> Optional[list]:
    """Embed ``texts``; None on timeout, error or invalid vectors."""
    try:
        vectors = await asyncio.wait_for(
            asyncio.to_thread(embedder, texts), _embed_timeout()
        )
    except Exception as e:  # includes asyncio.TimeoutError
        logger.warning("Backfill embedding call failed: %s", type(e).__name__)
        return None
    return vectors if vectors_valid(vectors, len(texts), dim) else None


async def backfill_embeddings(
    store: KGStore,
    *,
    limit: int = 50,
    embedder: Optional[Embedder] = None,
    embedding_dim: Optional[int] = None,
) -> Dict[str, int]:
    """Embed up to ``limit`` domain/persona nodes whose embedding is NULL.

    Never raises. Returns ``{"embedded", "failed", "remaining"}``;
    ``remaining`` is -1 when it could not be determined.
    """
    counts = {"embedded": 0, "failed": 0, "remaining": -1}
    try:
        rows = await store.nodes_missing_embeddings(limit=max(int(limit), 0))
        rows = [r for r in rows if r.get("node_type") != "user"]
        if rows:
            embedder = embedder or _default_embedder
            dim = embedding_dim
            if dim is None:

                def _resolve() -> int:
                    from database.embeddings import EmbeddingManager

                    return EmbeddingManager.get_instance().get_dimension()

                dim = await asyncio.to_thread(_resolve)
            texts = [f"{r['label']}\n{r.get('summary') or ''}".strip() for r in rows]
            vectors = await _embed(embedder, texts, dim)
            if vectors is None and len(rows) > 1:
                # One bad row must not block the whole batch: retry one by one.
                vectors = []
                for text in texts:
                    single = await _embed(embedder, [text], dim)
                    vectors.append(single[0] if single else None)
            elif vectors is None:
                vectors = [None]
            for row, vec in zip(rows, vectors):
                if vec is None:
                    counts["failed"] += 1
                    continue
                try:
                    await store.set_embedding(row["id"], vec)
                    counts["embedded"] += 1
                except Exception:
                    logger.warning(
                        "Backfill could not store embedding for node %s",
                        row.get("id"),
                        exc_info=True,
                    )
                    counts["failed"] += 1
    except Exception:
        logger.warning("Embedding backfill failed", exc_info=True)
    try:
        counts["remaining"] = await store.count_missing_embeddings()
    except Exception:
        logger.warning("Could not count nodes missing embeddings", exc_info=True)
    return counts


# ---------------------------------------------------------------------------
# Compile existing chats into memory
# ---------------------------------------------------------------------------

_SYNTHETIC_USERS = ("agent", "default")


async def _list_chats(store: KGStore, user_id: Optional[str]) -> List[Dict[str, Any]]:
    """Chats of real users: ``[{"chat_id", "user_id", "name"}]``, oldest first."""
    from sqlalchemy import text

    sql = text(
        """
        SELECT id, properties, created_at FROM nodes
        WHERE node_type = 'Chat'
        ORDER BY created_at
        """
    )
    async with store.db_manager.get_session() as session:
        rows = (await session.execute(sql)).mappings().all()
    chats = []
    for row in rows:
        props = row["properties"] or {}
        owner = props.get("user_id")
        if not owner or owner in _SYNTHETIC_USERS:
            continue
        if user_id and owner != user_id:
            continue
        chat_id = props.get("chat_id") or str(row["id"]).removeprefix("chat:")
        chats.append(
            {"chat_id": chat_id, "user_id": owner, "name": props.get("chat_name")}
        )
    return chats


async def _history_messages(store: KGStore, chat_id: str) -> List[Any]:
    """Visible user/assistant rows of a chat (no checkpoint) as LangChain messages."""
    from langchain_core.messages import AIMessage, HumanMessage
    from sqlalchemy import text

    sql = text(
        """
        SELECT id, content, properties FROM nodes
        WHERE node_type = 'ChatMessage' AND properties->>'chat_id' = :chat_id
        ORDER BY created_at, id
        """
    )
    async with store.db_manager.get_session() as session:
        rows = (await session.execute(sql, {"chat_id": chat_id})).mappings().all()
    messages: List[Any] = []
    for row in rows:
        props = row["properties"] or {}
        if props.get("internal") or props.get("message_type", "message") != "message":
            continue
        content = (row["content"] or "").strip()
        if not content:
            continue
        cls = AIMessage if props.get("role") == "model" else HumanMessage
        messages.append(cls(content=content, id=str(row["id"])))
    return messages


async def _latest_checkpoint(compiler: Any, chat_id: str) -> Optional[tuple]:
    """``(checkpoint_id, messages)`` of the chat's newest checkpoint, or None."""
    reader = await compiler._get_reader()
    snapshot = await reader.aget_state({"configurable": {"thread_id": chat_id}})
    if getattr(snapshot, "created_at", None) is None:
        return None
    checkpoint_id = ((snapshot.config or {}).get("configurable") or {}).get(
        "checkpoint_id"
    )
    messages = list((getattr(snapshot, "values", None) or {}).get("messages") or [])
    if not checkpoint_id or not messages:
        return None
    return checkpoint_id, messages


MAX_PASSES_PER_CHAT = 200


async def _compile_fully(
    compiler: Any,
    chat_id: str,
    checkpoint_id: str,
    user_id: str,
    messages: List[Any],
) -> Dict[str, Any]:
    """Compile a chat until it is fully processed.

    One compile call handles a bounded number of chunks and reports
    ``partial=True`` while more remain; the cursor marks the progress, so each
    further call continues after it. Results are summed. The hourly cap is not
    applied to this explicit, operator-run backfill.
    """
    total: Dict[str, Any] = {}
    for n in range(MAX_PASSES_PER_CHAT):
        result = await compiler.compile(
            chat_id,
            checkpoint_id,
            mode="chat",
            user_id=user_id,
            messages=messages,
            enforce_budget=False,
        )
        if result.get("status") != "compiled":
            return total if total else result
        for key, value in result.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value
            else:
                total[key] = value
        total["status"] = "compiled"
        if not result.get("partial"):
            total["partial"] = False
            return total
        logger.info("Backfill: chat %s pass %d done, more to process", chat_id, n + 1)
    logger.warning(
        "Backfill: chat %s still has unprocessed history after %d passes",
        chat_id,
        MAX_PASSES_PER_CHAT,
    )
    return total


async def compile_history(
    store: KGStore,
    compiler: Any,
    *,
    user_id: Optional[str] = None,
    limit: Optional[int] = None,
    dry_run: bool = False,
    progress: Optional[Any] = None,
) -> Dict[str, Any]:
    """Compile every existing chat of real users into memory (incremental).

    Chats with a LangGraph checkpoint are compiled from it; older chats from
    their stored message rows. The compiler's per-thread cursor and per-checkpoint
    keys make this safe to re-run: nothing is compiled twice. Never raises for a
    single bad chat: it is counted under ``failed`` and logged.
    """
    totals: Dict[str, Any] = {
        "chats": 0,
        "compiled": 0,
        "skipped": 0,
        "failed": 0,
        "deferred": 0,
        "incomplete": 0,
        "nodes_created": 0,
        "nodes_merged": 0,
        "edges_created": 0,
        "edges_reinforced": 0,
        "episodes": 0,
    }
    chats = await _list_chats(store, user_id)
    if limit is not None:
        chats = chats[: max(int(limit), 0)]
    for chat in chats:
        chat_id = chat["chat_id"]
        totals["chats"] += 1
        try:
            latest = await _latest_checkpoint(compiler, chat_id)
            if latest is not None:
                checkpoint_id, messages = latest
                source = "checkpoint"
            else:
                messages = await _history_messages(store, chat_id)
                last = messages[-1].id if messages else None
                checkpoint_id = f"history:{chat_id}:{last}"
                source = "history"
            if not messages:
                totals["skipped"] += 1
                logger.info("Backfill: chat %s has no messages; skipped", chat_id)
                continue
            if dry_run:
                logger.info(
                    "Backfill (dry run): chat %s user=%s %s messages=%d",
                    chat_id,
                    chat["user_id"],
                    source,
                    len(messages),
                )
                continue
            result = await _compile_fully(
                compiler, chat_id, checkpoint_id, chat["user_id"], messages
            )
        except Exception as e:
            totals["failed"] += 1
            logger.warning(
                "Backfill: chat %s failed: %s: %s", chat_id, type(e).__name__, e
            )
            continue
        if result.get("status") == "compiled":
            totals["compiled"] += 1
            for key in ("nodes_created", "nodes_merged", "edges_created", "edges_reinforced"):
                totals[key] += result.get(key, 0)
            if result.get("episode"):
                totals["episodes"] += 1
            if result.get("partial"):
                totals["incomplete"] += 1
        elif result.get("status") == "deferred":
            totals["deferred"] += 1
        else:
            totals["skipped"] += 1
        if progress:
            progress(chat, result)
    return totals
