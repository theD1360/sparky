"""Store methods behind ``read_chat`` / ``search_chats`` (see ``chat_index``).

Two kinds of rows are touched:

* the legacy graph table ``nodes``: ``Chat`` nodes (properties ``user_id``, ``chat_id``,
  ``chat_name``, optional ``delegate``) and the ``ChatMessage`` nodes linked to them by
  ``CONTAINS`` edges. Only read here;
* ``kg_nodes`` rows of node type ``chat_chunk``: private passages of one user (domain
  namespace, ``user_id`` set, like ``doc_chunk``), one per turn (or piece of a long turn),
  with provenance ``{origin, chat_id, turn_start, turn_end, part, chat_title, at}``.

Every read takes the user id and filters on it: nothing here can reach another user's chat.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

CHUNK_TYPE = "chat_chunk"
_SUMMARY_CAP = 2000


def _fts_floor_factor() -> float:
    try:
        return max(0.0, float((os.getenv("SPARKY_DOCUMENT_FTS_FLOOR_FACTOR") or "").strip() or 0.5))
    except ValueError:
        return 0.5


class ChatPassagesMixin:
    """Mixed into ``KGStore``; needs ``self.session``."""

    # -- the chats themselves (legacy ``nodes`` table) ---------------------------------

    async def chat_owner_info(self, chat_id: str, *, session: Any = None) -> Optional[Dict[str, Any]]:
        """``{chat_id, user_id, name, delegate, created_at}`` of a chat, or None."""
        chat_id = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id, label, created_at, CAST(properties AS jsonb) AS p "
                        "FROM nodes WHERE id = :id AND node_type = 'Chat'"
                    ),
                    {"id": f"chat:{chat_id}"},
                )
            ).mappings().first()
        return _chat_row(row) if row else None

    async def list_user_chats(self, user_id: str, *, session: Any = None) -> List[Dict[str, Any]]:
        """The caller's own chats (newest first): ``{chat_id, user_id, name, delegate, created_at}``."""
        if not user_id:
            raise ValueError("list_user_chats requires a user_id")
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id, label, created_at, CAST(properties AS jsonb) AS p FROM nodes "
                        "WHERE node_type = 'Chat' AND CAST(properties AS jsonb)->>'user_id' = :u "
                        "ORDER BY created_at DESC, id"
                    ),
                    {"u": user_id},
                )
            ).mappings().all()
        return [_chat_row(r) for r in rows]

    async def list_all_chats(self, *, session: Any = None) -> List[Dict[str, Any]]:
        """Every chat with an owner (the reindex job)."""
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id, label, created_at, CAST(properties AS jsonb) AS p FROM nodes "
                        "WHERE node_type = 'Chat' ORDER BY created_at, id"
                    )
                )
            ).mappings().all()
        return [c for c in (_chat_row(r) for r in rows) if c["user_id"]]

    async def load_chat_messages(self, chat_id: str, *, session: Any = None) -> List[Dict[str, Any]]:
        """The chat's ``ChatMessage`` rows in order: ``{id, content, role, internal,
        message_type, created_at}`` (tool and internal rows included; the caller filters)."""
        chat_id = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT n.id, n.content, n.created_at, CAST(n.properties AS jsonb) AS p "
                        "FROM edges e JOIN nodes n ON n.id = e.target_id "
                        "WHERE e.source_id = :c AND e.edge_type = 'CONTAINS' "
                        "AND n.node_type = 'ChatMessage' "
                        "ORDER BY n.created_at, n.id"
                    ),
                    {"c": f"chat:{chat_id}"},
                )
            ).mappings().all()
        out = []
        for r in rows:
            p = r["p"] if isinstance(r["p"], dict) else {}
            out.append(
                {
                    "id": r["id"], "content": r["content"] or "",
                    "role": p.get("role") or "user", "internal": bool(p.get("internal")),
                    "message_type": p.get("message_type") or "message",
                    "created_at": r["created_at"],
                }
            )
        return out

    async def episode_thread_id(self, user_id: str, episode_id: str, *, session: Any = None) -> Optional[str]:
        """The chat (thread) an episode of ``user_id`` summarises, or None."""
        try:
            uuid.UUID(str(episode_id))
        except ValueError:
            return None
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT provenance->>'thread_id' FROM kg_nodes "
                        "WHERE id = CAST(:id AS uuid) AND namespace = CAST('persona' AS kg_namespace) "
                        "AND node_type = 'episode' AND user_id = :u"
                    ),
                    {"id": str(episode_id), "u": user_id},
                )
            ).first()
        return str(row[0]).split(":task:", 1)[0] if row and row[0] else None

    async def chat_titles(self, chat_ids: Sequence[str], *, session: Any = None) -> Dict[str, str]:
        """Current names of chats (a rename after indexing shows up in citations)."""
        ids = [f"chat:{c}" for c in dict.fromkeys(chat_ids) if c]
        if not ids:
            return {}
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id, label, CAST(properties AS jsonb)->>'chat_name' AS name "
                        "FROM nodes WHERE id = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
            ).mappings().all()
        return {str(r["id"])[len("chat:"):]: (r["name"] or r["label"] or "") for r in rows}

    # -- passages ----------------------------------------------------------------------

    async def chat_passage_cursor(self, user_id: str, chat_id: str, *, session: Any = None) -> int:
        """The highest turn number already indexed for the chat (0 when none)."""
        async with self.session(session) as s:
            value = (
                await s.execute(
                    text(
                        "SELECT max((provenance->>'turn_end')::int) FROM kg_nodes "
                        "WHERE namespace = CAST('domain' AS kg_namespace) AND node_type = 'chat_chunk' "
                        "AND user_id = :u AND provenance->>'chat_id' = :c"
                    ),
                    {"u": user_id, "c": chat_id},
                )
            ).scalar()
        return int(value or 0)

    async def replace_chat_passages(
        self,
        user_id: str,
        chat_id: str,
        from_turn: int,
        passages: Sequence[Dict[str, Any]],
        *,
        session: Any = None,
    ) -> int:
        """In ONE transaction: delete the chat's passages of turn ``from_turn`` and later,
        then insert ``passages`` (``label``, ``summary``, ``embedding``, ``provenance``).
        ``from_turn=1`` replaces the whole chat. Returns the number inserted."""
        if not user_id or not chat_id:
            raise ValueError("replace_chat_passages requires a user_id and a chat_id")
        from knowledge_graph.store import vector_literal

        async with self.session(session) as s:
            await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                    "AND node_type = 'chat_chunk' AND user_id = :u "
                    "AND provenance->>'chat_id' = :c AND (provenance->>'turn_start')::int >= :t"
                ),
                {"u": user_id, "c": chat_id, "t": int(from_turn)},
            )
            rows = [
                {
                    "id": uuid.uuid4(), "label": p["label"][:200],
                    "summary": (p.get("summary") or "")[:_SUMMARY_CAP],
                    "embedding": vector_literal(p["embedding"]),
                    "provenance": json.dumps({**p["provenance"], "chat_id": chat_id, "origin": "chat"}),
                    "user_id": user_id,
                }
                for p in passages
            ]
            if rows:
                await s.execute(
                    text(
                        "INSERT INTO kg_nodes (id, namespace, node_type, label, summary, embedding, "
                        "provenance, user_id) VALUES (:id, CAST('domain' AS kg_namespace), 'chat_chunk', "
                        ":label, :summary, CAST(:embedding AS vector), CAST(:provenance AS jsonb), :user_id)"
                    ),
                    rows,
                )
            return len(rows)

    async def delete_chat_passages(self, chat_id: str, *, session: Any = None) -> int:
        """Delete every passage of a (deleted) chat and of its task threads."""
        if not chat_id:
            return 0
        chat_id = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                    "AND node_type = 'chat_chunk' AND provenance->>'chat_id' = :c"
                ),
                {"c": chat_id},
            )
            return int(res.rowcount or 0)

    async def delete_chat_passages_for_user(self, user_id: str, *, session: Any = None) -> int:
        """Delete all passages of a user (user deletion)."""
        if not user_id:
            raise ValueError("delete_chat_passages_for_user requires a user_id")
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                    "AND node_type = 'chat_chunk' AND user_id = :u"
                ),
                {"u": user_id},
            )
            return int(res.rowcount or 0)

    async def search_chat_chunks(
        self,
        user_id: str,
        embedding: Sequence[float],
        query: str = "",
        *,
        k: int = 6,
        min_similarity: float = 0.0,
        mode: str = "hybrid",
        chat_id: Optional[str] = None,
        exclude_chat_id: Optional[str] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN chat passages (never another user's), best first.

        Same ranking as ``search_doc_chunks``: ``vector`` is cosine at ``min_similarity`` or
        better; ``hybrid`` fuses it (reciprocal rank, k=60) with a full-text ranking over the
        passage text, keeping exact-term hits below the similarity floor. ``chat_id`` limits the
        search to one chat, ``exclude_chat_id`` leaves one out (the current chat). Rows: id,
        label, summary, provenance, similarity, fts_rank, score."""
        if not user_id:
            raise ValueError("search_chat_chunks requires a user_id")
        if mode not in ("vector", "hybrid"):
            raise ValueError(f"unknown search mode {mode!r}")
        from knowledge_graph.store import vector_literal

        k = max(1, int(k))
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding), "user_id": user_id,
            "min_similarity": min_similarity, "k": k, "n": 4 * k,
            "fts_floor": min_similarity * _fts_floor_factor(),
        }
        conds = ""
        if chat_id:
            conds += " AND provenance->>'chat_id' = :chat"
            params["chat"] = str(chat_id).split(":task:", 1)[0]
        if exclude_chat_id:
            conds += " AND COALESCE(provenance->>'chat_id', '') <> :exclude"
            params["exclude"] = str(exclude_chat_id).split(":task:", 1)[0]
        base = (
            "namespace = CAST('domain' AS kg_namespace) AND node_type = 'chat_chunk' "
            f"AND user_id = :user_id{conds}"
        )
        vec_cte = f"""
            SELECT id, sim, row_number() OVER (ORDER BY sim DESC, id) AS rn FROM (
                SELECT id, 1 - (embedding <=> CAST(:embedding AS vector)) AS sim
                FROM kg_nodes
                WHERE {base} AND embedding IS NOT NULL
                ORDER BY embedding <=> CAST(:embedding AS vector)
                LIMIT :n
            ) cand WHERE sim >= :min_similarity
        """
        cols = (
            "n.id, n.label, n.summary, n.provenance, "
            "CASE WHEN n.embedding IS NULL THEN NULL "
            "ELSE 1 - (n.embedding <=> CAST(:embedding AS vector)) END AS similarity"
        )
        q = " ".join((query or "").split())
        if mode == "vector" or not q:
            sql = text(
                f"""
                WITH v AS ({vec_cte})
                SELECT {cols}, NULL::double precision AS fts_rank, v.sim AS score
                FROM v JOIN kg_nodes n ON n.id = v.id
                ORDER BY v.sim DESC, n.id
                LIMIT :k
                """
            )
        else:
            params["q"] = q
            fts = "to_tsvector('english', coalesce(summary, ''))"
            sql = text(
                f"""
                WITH v AS ({vec_cte}),
                f AS (
                    SELECT id,
                           ts_rank_cd({fts}, websearch_to_tsquery('english', :q)) AS fts_rank,
                           row_number() OVER (
                               ORDER BY ts_rank_cd({fts}, websearch_to_tsquery('english', :q)) DESC, id
                           ) AS rn
                    FROM kg_nodes
                    WHERE {base}
                      AND {fts} @@ websearch_to_tsquery('english', :q)
                      AND (embedding IS NULL OR
                           1 - (embedding <=> CAST(:embedding AS vector)) >= :fts_floor)
                    ORDER BY fts_rank DESC, id
                    LIMIT :n
                ),
                fused AS (
                    SELECT COALESCE(v.id, f.id) AS id, f.fts_rank,
                           COALESCE(1.0 / (60 + v.rn), 0) + COALESCE(1.0 / (60 + f.rn), 0) AS score
                    FROM v FULL OUTER JOIN f ON v.id = f.id
                )
                SELECT {cols}, fused.fts_rank, fused.score
                FROM fused JOIN kg_nodes n ON n.id = fused.id
                ORDER BY fused.score DESC, fused.fts_rank DESC NULLS LAST, n.id
                LIMIT :k
                """
            )
        async with self.session(session) as s:
            try:
                async with s.begin_nested():
                    await s.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
                    await s.execute(text("SET LOCAL hnsw.max_scan_tuples = 20000"))
            except Exception:  # pgvector < 0.8 does not know the setting
                pass
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def chat_passage_count(self, user_id: str, chat_id: str, *, session: Any = None) -> int:
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                            "AND node_type = 'chat_chunk' AND user_id = :u AND provenance->>'chat_id' = :c"
                        ),
                        {"u": user_id, "c": chat_id},
                    )
                ).scalar()
                or 0
            )


def _chat_row(row: Any) -> Dict[str, Any]:
    p = row["p"] if isinstance(row["p"], dict) else {}
    cid = p.get("chat_id") or str(row["id"]).removeprefix("chat:")
    return {
        "chat_id": cid, "user_id": p.get("user_id"),
        "name": p.get("chat_name") or row["label"] or "",
        "delegate": isinstance(p.get("delegate"), dict),
        "learning": p.get("learning_enabled") is not False,
        "created_at": row["created_at"],
    }
