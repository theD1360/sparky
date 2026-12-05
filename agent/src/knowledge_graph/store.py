"""SQL access layer for the two-namespace knowledge graph (kg_nodes / kg_edges).

All SQL uses bound parameters. Every method accepts an optional ``session`` so a
caller (the compiler) can run many operations in ONE transaction; with
``session=None`` the method opens, commits and closes its own.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from knowledge_graph import kg_types as _kg_types
from knowledge_graph import relevance as _relevance
from knowledge_graph.schema import (
    EPISODE_NODE_TYPE,
    ORIGIN_CONVERSATION,
    PERSONA_NODE_TYPES,
    conversation_text_is_safe,
    is_conversation_provenance,
    normalize_label,
    owner_name_variants,
    subject_key_of,
)
from knowledge_graph.self_model import (
    SELF_NODE_TYPES,
    evaluate_gate,
    evidence_only,
    evidence_summary,
    is_safe_self_text,
    merge_self_provenance,
    self_min_evidence,
    sort_active,
)

logger = logging.getLogger(__name__)

SUMMARY_CAP = 2000
SOURCES_CAP = 20
EDGE_WEIGHT_STEP = 0.25
EDGE_WEIGHT_MAX = _relevance.EDGE_WEIGHT_MAX
DEFAULT_PERSONA_MIN_EVIDENCE = 3


def persona_min_evidence() -> int:
    """Edge evidence an INFERRED persona item needs before it is shown.

    Items the user stated explicitly are stored with this much evidence, so they
    pass the same gate immediately (``SPARKY_PERSONA_MIN_EVIDENCE``, default 3).
    """
    try:
        value = int(os.getenv("SPARKY_PERSONA_MIN_EVIDENCE") or "")
    except ValueError:
        return DEFAULT_PERSONA_MIN_EVIDENCE
    return value if value > 0 else DEFAULT_PERSONA_MIN_EVIDENCE


# Predicate (on kg_nodes columns) true when none of a conversation-derived node's
# source threads ever carried an MCP-sourced turn (``kg_self_tainted_threads``).
_NOT_TAINTED_SQL = """NOT EXISTS (
        SELECT 1
        FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(provenance->'sources') = 'array'
                 THEN provenance->'sources' ELSE '[]'::jsonb END) src
        JOIN kg_self_tainted_threads tt ON tt.thread_id = src->>'thread_id'
    )"""

# Node types a new node may be merged into (never generated proposals).
_MERGEABLE_TYPES = list(_kg_types.mergeable_node_types())


def vector_literal(embedding: Sequence[float]) -> str:
    """Format an embedding as a pgvector text literal, e.g. ``[0.1,0.2]``."""
    return "[" + ",".join(repr(float(x)) for x in embedding) + "]"


def _source_entry(provenance: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "thread_id": provenance.get("thread_id"),
        "checkpoint_id": provenance.get("checkpoint_id"),
        "source_urls": list(provenance.get("source_urls") or []),
        "snippet": provenance.get("snippet") or "",
        **({"source": provenance["source"]} if provenance.get("source") else {}),
    }


def _subject_fields(new: Dict[str, Any]) -> Dict[str, Any]:
    """Who a third-party note is about / who said it (never set for owner facts)."""
    if not subject_key_of(new):
        return {}
    out: Dict[str, Any] = {"subject": dict(new["subject"])}
    if new.get("speaker"):
        out["speaker"] = new["speaker"]
    return out


def _conversation_fields(new: Dict[str, Any]) -> Dict[str, Any]:
    """Provenance of a conversation-derived (private) domain node: where it came
    from, who said it, and that no source backs it."""
    if new.get("origin") != ORIGIN_CONVERSATION:
        return {}
    return {
        "origin": ORIGIN_CONVERSATION,
        "speaker": new.get("speaker") or "user",
        "uncited": True,
    }


def merge_node_provenance(
    existing: Optional[Dict[str, Any]], new: Dict[str, Any]
) -> Dict[str, Any]:
    """Merge a new sighting into a node's provenance (see module docs for shape).

    The ``subject`` / ``speaker`` of a third-party note are set by the sighting
    that creates it and never changed by a merge (merges only happen between
    nodes of the same subject).
    """
    entry = _source_entry(new)
    if not existing:
        first = {
            **entry,
            **_subject_fields(new),
            **_conversation_fields(new),
            "sources": [dict(entry)],
        }
        if new.get("self"):
            first["self"] = merge_self_provenance(None, new["self"])
        return first
    merged = dict(existing)
    if existing.get("origin") == ORIGIN_CONVERSATION and new.get("speaker") == "user":
        merged["speaker"] = "user"  # the user said it at least once
    if new.get("self") or existing.get("self"):
        merged["self"] = merge_self_provenance(existing.get("self"), new.get("self"))
    sources = [dict(s) for s in (existing.get("sources") or [])]
    urls = list(existing.get("source_urls") or [])
    for url in entry["source_urls"]:
        if url not in urls:
            urls.append(url)
    merged["source_urls"] = urls
    if not sources or sources[-1] != entry:
        sources.append(entry)
    merged["sources"] = sources[-SOURCES_CAP:]
    return merged


def _merge_summary(existing: Optional[str], new: Optional[str]) -> str:
    existing = (existing or "").strip()
    new = (new or "").strip()
    if not new or new in existing:
        return existing
    if not existing:
        return new[:SUMMARY_CAP]
    return (existing + "\n" + new)[:SUMMARY_CAP]


def _check_scope(
    namespace: str, user_id: Optional[str], private: bool = False
) -> None:
    """Domain and self nodes are global (no user); persona nodes need an owner.

    ``private=True`` (domain only) is the explicit opt-in for a PRIVATE domain
    node: knowledge learned from one user's conversations, stored with that
    ``user_id`` and visible to that user alone. A ``user_id`` on a domain scope
    without the opt-in is still rejected, so shared knowledge can never be
    written (or matched) as private by accident.
    """
    if namespace == "persona":
        if not user_id:
            raise ValueError("persona namespace requires a user_id")
    elif namespace == "domain":
        if private and not user_id:
            raise ValueError("a private domain scope requires a user_id")
        if user_id is not None and not private:
            raise ValueError("domain namespace must not have a user_id")
    elif namespace == "self":
        if user_id is not None:
            raise ValueError("self namespace must not have a user_id")
    else:
        raise ValueError(f"unknown namespace: {namespace!r}")


class KGStore:
    """Persistence operations for kg_nodes and kg_edges."""

    def __init__(self, db_manager: Any, redis_client: Any = None):
        self.db_manager = db_manager
        # Only for the read-time taint fallback (see ``_tainted_threads_among``);
        # resolved lazily from the shared bus client when not given.
        self._redis_client = redis_client

    # -- session handling -------------------------------------------------

    @asynccontextmanager
    async def session(self, session: Any = None) -> AsyncIterator[Any]:
        """Yield ``session`` if given, else a fresh transactional session."""
        if session is not None:
            yield session
            return
        async with self.db_manager.get_session() as own:
            yield own

    async def lock_scope(
        self,
        namespace: str,
        user_id: Optional[str] = None,
        *,
        private: bool = False,
        session: Any,
    ) -> None:
        """Take a transaction-scoped advisory lock for one node scope.

        One lock for the shared domain namespace, one per user for that user's
        PRIVATE domain nodes (``private=True``), one for the global self
        namespace, one per user for persona. Callers
        that run find-then-insert / read-modify-write node sequences must hold
        it so concurrent writers serialise. Released at commit/rollback. When
        taking several, take domain first (shared, then private), then self,
        then persona.
        """
        _check_scope(namespace, user_id, private)
        if namespace == "domain":
            scope = f"domain:{user_id}" if private else "domain"
        else:
            scope = namespace if namespace == "self" else f"persona:{user_id}"
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
            {"k": f"kg_scope:{scope}"},
        )

    # -- nodes --------------------------------------------------------------

    async def find_similar(
        self,
        namespace: str,
        embedding: Sequence[float],
        *,
        user_id: Optional[str] = None,
        threshold: float = 0.88,
        limit: int = 1,
        node_types: Optional[Sequence[str]] = None,
        subject_key: Optional[str] = None,
        private: bool = False,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Nodes in the same namespace/scope with cosine similarity > threshold.

        Persona nodes only match a node of the SAME subject: ``subject_key`` ""
        is the account owner (and every node written before subjects existed),
        any other key is a third party ("walken" never matches "").
        ``None`` applies no subject filter.

        Domain scopes never mix: the shared scope (default) only sees shared
        nodes (``user_id IS NULL``), a ``private=True`` scope only that user's own
        private nodes. So a private (conversation-derived) node can never merge
        into a shared cited node, nor into another user's node, nor the reverse.
        """
        _check_scope(namespace, user_id, private)
        scope = (
            "user_id = :user_id"
            if namespace == "persona" or private
            else "user_id IS NULL"
        )
        type_filter = "AND node_type = ANY(:node_types)" if node_types else ""
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding),
            "namespace": namespace,
            "threshold": threshold,
            "limit": limit,
        }
        if subject_key is not None and namespace == "persona":
            type_filter += (
                " AND COALESCE(provenance->'subject'->>'key', '') = :subject_key"
            )
            params["subject_key"] = subject_key
        if namespace == "persona" or private:
            params["user_id"] = user_id
        if node_types:
            params["node_types"] = list(node_types)
        sql = text(
            f"""
            SELECT id, node_type, label, summary, provenance,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST(:namespace AS kg_namespace)
              AND embedding IS NOT NULL
              AND {scope}
              {type_filter}
              AND 1 - (embedding <=> CAST(:embedding AS vector)) > :threshold
            ORDER BY similarity DESC
            LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def find_exact_label(
        self,
        user_id: str,
        node_type: str,
        label: str,
        subject_key: str = "",
        *,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's persona nodes with the same type, subject and normalised
        label (casefold, whitespace collapsed), oldest first."""
        _check_scope("persona", user_id)
        wanted = normalize_label(label)
        if not wanted:
            return []
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance, created_at
            FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = :node_type
              AND COALESCE(provenance->'subject'->>'key', '') = :subject_key
              AND lower(regexp_replace(btrim(label), '\\s+', ' ', 'g')) = :lowered
            ORDER BY created_at, id
            """
        )
        params = {
            "user_id": user_id,
            "node_type": node_type,
            "subject_key": subject_key or "",
            "lowered": wanted.lower(),
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows if normalize_label(r["label"]) == wanted]

    async def insert_node(
        self,
        namespace: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Optional[Sequence[float]],
        provenance: Dict[str, Any],
        *,
        user_id: Optional[str] = None,
        private: bool = False,
        session: Any = None,
    ) -> uuid.UUID:
        """Insert a node unconditionally (no similarity merge)."""
        _check_scope(namespace, user_id, private)
        sql = text(
            """
            INSERT INTO kg_nodes
                (namespace, node_type, label, summary, embedding, provenance, user_id)
            VALUES
                (CAST(:namespace AS kg_namespace), :node_type, :label, :summary,
                 CAST(:embedding AS vector), CAST(:provenance AS jsonb), :user_id)
            RETURNING id
            """
        )
        params = {
            "namespace": namespace,
            "node_type": node_type,
            "label": label,
            "summary": (summary or "")[:SUMMARY_CAP],
            "embedding": vector_literal(embedding) if embedding is not None else None,
            "provenance": json.dumps(provenance),
            "user_id": user_id,
        }
        async with self.session(session) as s:
            return (await s.execute(sql, params)).scalar_one()

    async def upsert_node(
        self,
        namespace: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        provenance: Dict[str, Any],
        *,
        user_id: Optional[str] = None,
        threshold: float = 0.88,
        replace_summary: bool = False,
        private: bool = False,
        session: Any = None,
    ) -> Tuple[uuid.UUID, bool]:
        """Insert a node, or merge into a near-duplicate. Returns (id, created).

        A persona node whose normalised label (casefold, whitespace collapsed)
        equals an existing node's label of the same owner, type and subject
        merges into that node whatever the embedding similarity: two summaries
        of "the same thing" under one label embed far apart (measured 0.79-0.87)
        and would otherwise never accumulate evidence toward the gate.

        ``private=True`` (domain only) writes / matches the user's PRIVATE
        conversation-derived nodes (see ``_check_scope``).

        ``replace_summary`` makes the new summary AND label win over the merged
        node's old ones (an explicit user statement corrects what was stored
        before; the label must keep describing the summary).

        The caller must hold ``lock_scope`` for this scope in the same
        transaction, otherwise concurrent writers can duplicate or overwrite.
        """
        _check_scope(namespace, user_id, private)
        async with self.session(session) as s:
            matches: List[Dict[str, Any]] = []
            if namespace == "persona":
                matches = await self.find_exact_label(
                    user_id,
                    node_type,
                    label,
                    subject_key_of(provenance),
                    session=s,
                )
            if not matches:
                # Persona and self nodes only ever merge with the same type: a
                # "goal" must never swallow a "fact", a "lesson" never a
                # "self_fact".
                matches = await self.find_similar(
                    namespace,
                    embedding,
                    user_id=user_id,
                    threshold=threshold,
                    limit=1,
                    node_types=(
                        [node_type]
                        if namespace in ("persona", "self")
                        else _MERGEABLE_TYPES
                    ),
                    # A statement about somebody else never merges into the
                    # owner's node (or into another person's), whatever the
                    # caller is.
                    subject_key=(
                        subject_key_of(provenance) if namespace == "persona" else None
                    ),
                    private=private,
                    session=s,
                )
            if matches:
                match = matches[0]
                if namespace == "self":
                    # TEXT OWNERSHIP: a merge never appends. The text is only
                    # replaced when the caller says the sighting may (an admin);
                    # otherwise this sighting is evidence only.
                    replaced = bool(replace_summary and (label or "").strip())
                    merged_summary = (
                        (summary or "").strip()[:SUMMARY_CAP]
                        if replaced
                        else match.get("summary") or ""
                    )
                    new_prov = provenance
                    if not replaced:
                        new_prov = {
                            **{k: v for k, v in provenance.items() if k != "self"},
                            "self": evidence_only(provenance.get("self")),
                        }
                    merged_prov = merge_node_provenance(match.get("provenance"), new_prov)
                else:
                    merged_summary = (
                        (summary or "").strip()[:SUMMARY_CAP]
                        if replace_summary and (summary or "").strip()
                        else _merge_summary(match.get("summary"), summary)
                    )
                    merged_prov = merge_node_provenance(
                        match.get("provenance"), provenance
                    )
                    replaced = bool(
                        replace_summary
                        and (summary or "").strip()
                        and (label or "").strip()
                    )
                await s.execute(
                    text(
                        """
                        UPDATE kg_nodes
                        SET summary = :summary,
                            label = CASE WHEN :replace_label THEN :label ELSE label END,
                            provenance = CAST(:provenance AS jsonb),
                            updated_at = now()
                        WHERE id = :id
                        """
                    ),
                    {
                        "summary": merged_summary,
                        "label": label,
                        "replace_label": replaced,
                        "provenance": json.dumps(merged_prov),
                        "id": match["id"],
                    },
                )
                return match["id"], False
            node_id = await self.insert_node(
                namespace,
                node_type,
                label,
                summary,
                embedding,
                merge_node_provenance(None, provenance),
                user_id=user_id,
                private=private,
                session=s,
            )
            return node_id, True

    async def chat_learning_enabled(self, thread_id: str, *, session: Any = None) -> bool:
        """False when the chat's owner turned "Don't learn from this chat" on.

        Stored on the chat node (``nodes.properties.learning_enabled``); a missing
        flag, chat or non-chat thread (research) means learning is on. Worker task
        threads (``<chat_id>:task:<id>``) follow their chat. Errors propagate so a
        compile is retried rather than learning from a chat that opted out.
        """
        chat_id = str(thread_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT CAST(properties AS jsonb)->>'learning_enabled' "
                        "FROM nodes WHERE id = :id"
                    ),
                    {"id": f"chat:{chat_id}"},
                )
            ).first()
        return not (row is not None and row[0] == "false")

    async def get_or_create_user_anchor(
        self, user_id: str, session: Any = None
    ) -> uuid.UUID:
        """The per-user persona anchor node (exactly one per user)."""
        async with self.session(session) as s:
            # Serialise concurrent creators for the same user within the txn.
            await s.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"kg_anchor:{user_id}"},
            )
            row = (
                await s.execute(
                    text(
                        """
                        SELECT id FROM kg_nodes
                        WHERE namespace = CAST('persona' AS kg_namespace)
                          AND node_type = 'user' AND user_id = :user_id
                        LIMIT 1
                        """
                    ),
                    {"user_id": user_id},
                )
            ).first()
            if row:
                return row[0]
            return await self.insert_node(
                "persona",
                "user",
                user_id,
                "",
                None,
                {"anchor": True},
                user_id=user_id,
                session=s,
            )

    async def get_node(
        self, node_id: uuid.UUID, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        sql = text(
            """
            SELECT id, namespace, node_type, label, summary, provenance, user_id,
                   created_at, updated_at, embedding IS NOT NULL AS has_embedding
            FROM kg_nodes WHERE id = :id
            """
        )
        async with self.session(session) as s:
            row = (await s.execute(sql, {"id": node_id})).mappings().first()
        return dict(row) if row else None

    async def nodes_missing_embeddings(
        self, limit: int = 100, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Embeddable nodes (not user anchors) whose embedding is NULL."""
        sql = text(
            """
            SELECT id, namespace, node_type, label, summary
            FROM kg_nodes
            WHERE embedding IS NULL AND node_type <> 'user'
            ORDER BY created_at
            LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"limit": limit})).mappings().all()
        return [dict(r) for r in rows]

    async def count_missing_embeddings(self, session: Any = None) -> int:
        """Number of embeddable nodes (not user anchors) with a NULL embedding."""
        sql = text(
            "SELECT count(*) FROM kg_nodes "
            "WHERE embedding IS NULL AND node_type <> 'user'"
        )
        async with self.session(session) as s:
            return int((await s.execute(sql)).scalar() or 0)

    async def delete_persona(self, user_id: str, *, session: Any = None) -> int:
        """Delete every persona node of ``user_id`` (anchor included).

        Edges go with their nodes by FK cascade. Domain nodes and other users'
        persona are never touched. Returns the number of nodes deleted.
        """
        if not user_id:
            raise ValueError("delete_persona requires a user_id")
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
            """
        )
        async with self.session(session) as s:
            result = await s.execute(sql, {"user_id": user_id})
            return int(result.rowcount or 0)

    async def persona_find(
        self,
        user_id: str,
        *,
        node_id: Optional[uuid.UUID] = None,
        embedding: Optional[Sequence[float]] = None,
        query: Optional[str] = None,
        k: int = 5,
        min_similarity: float = 0.6,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN persona facts (never the anchor, episodes, domain or
        another user's) by id, or matching ``query`` by meaning or by words.

        No evidence gate: this is for showing and removing what is stored, so
        low-evidence inferred items are included too. Rows carry ``similarity``
        (None without an embedding) and ``text_match`` (the words matched).
        """
        if not user_id:
            raise ValueError("persona_find requires a user_id")
        types = list(PERSONA_NODE_TYPES)
        params: Dict[str, Any] = {"user_id": user_id, "types": types, "k": max(1, k)}
        select = """
            SELECT id, node_type, label, summary, provenance, updated_at
        """
        base = """
            FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = ANY(:types)
        """
        if node_id is not None:
            params["id"] = node_id
            sql = text(select + base + " AND id = :id")
        else:
            conds = []
            sim = "NULL::double precision"
            text_match = "FALSE"
            if embedding is not None:
                params["embedding"] = vector_literal(embedding)
                params["min_similarity"] = min_similarity
                sim = "1 - (embedding <=> CAST(:embedding AS vector))"
                conds.append(
                    "(embedding IS NOT NULL AND "
                    "1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity)"
                )
            q = " ".join((query or "").split())
            if len(q) >= 3:
                params["pat"] = (
                    "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                )
                text_match = "(label ILIKE :pat ESCAPE '\\' OR summary ILIKE :pat ESCAPE '\\')"
                conds.append(text_match)
            if not conds:
                return []
            sql = text(
                f"{select}, {sim} AS similarity, {text_match} AS text_match {base} "
                f"AND ({' OR '.join(conds)}) "
                "ORDER BY similarity DESC NULLS LAST, updated_at DESC LIMIT :k"
            )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def third_party_search(
        self,
        user_id: str,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's private notes about OTHER people (``provenance.subject``),
        most similar first. They have no anchor edge, so ``persona_search`` never
        returns them; rows carry ``provenance`` so callers can label the subject."""
        if not user_id:
            raise ValueError("third_party_search requires a user_id")
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance, updated_at,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = ANY(:types)
              AND COALESCE(provenance->'subject'->>'key', '') <> ''
              AND embedding IS NOT NULL
              AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :k
            """
        )
        params = {
            "user_id": user_id,
            "types": list(PERSONA_NODE_TYPES),
            "embedding": vector_literal(embedding),
            "min_similarity": min_similarity,
            "k": max(1, k),
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def delete_third_party_for_threads(
        self, thread_ids: Sequence[str], *, session: Any = None
    ) -> int:
        """Delete third-party notes learned ONLY from these chats (any user: chat
        ids are unique). They have no anchor edge, so this works off provenance."""
        threads = [str(t) for t in thread_ids or [] if t]
        if not threads:
            return 0
        sql = text(
            """
            DELETE FROM kg_nodes n
            WHERE n.namespace = CAST('persona' AS kg_namespace)
              AND COALESCE(n.provenance->'subject'->>'key', '') <> ''
              AND jsonb_typeof(n.provenance->'sources') = 'array'
              AND jsonb_array_length(n.provenance->'sources') > 0
              AND NOT EXISTS (
                  SELECT 1 FROM jsonb_array_elements(n.provenance->'sources') s
                  WHERE NOT (COALESCE(s->>'thread_id', '') = ANY(:threads))
                     OR COALESCE(s->>'source', '') = 'remember'
              )
            """
        )
        # Surviving notes drop the purged chats from their sources (so the last
        # remaining chat's purge can delete them), but keep "remember" entries.
        prune = text(
            """
            UPDATE kg_nodes n
            SET provenance = jsonb_set(
                n.provenance, '{sources}',
                COALESCE((
                    SELECT jsonb_agg(s) FROM jsonb_array_elements(
                        n.provenance->'sources') s
                    WHERE NOT (COALESCE(s->>'thread_id', '') = ANY(:threads))
                       OR COALESCE(s->>'source', '') = 'remember'
                ), '[]'::jsonb))
            WHERE n.namespace = CAST('persona' AS kg_namespace)
              AND COALESCE(n.provenance->'subject'->>'key', '') <> ''
              AND jsonb_typeof(n.provenance->'sources') = 'array'
            """
        )
        async with self.session(session) as s:
            deleted = int((await s.execute(sql, {"threads": threads})).rowcount or 0)
            await s.execute(prune, {"threads": threads})
            return deleted

    async def owner_names(self, user_id: Optional[str], *, session: Any = None) -> List[str]:
        """Names that mean the account owner: username plus any display name /
        aliases kept in the user record's ``extradata``, and the FIRST word of
        each (the first name; never the last name, see ``owner_name_variants``). Never raises; [] when the record cannot
        be read (the owner test then fails closed)."""
        if not user_id:
            return []
        try:
            async with self.session(session) as s:
                row = (
                    await s.execute(
                        text("SELECT username, extradata FROM users WHERE id = :id"),
                        {"id": user_id},
                    )
                ).first()
        except Exception:
            logger.warning("Could not read the owner's names", exc_info=True)
            return []
        if not row:
            return []
        names: List[str] = [str(row[0])] if row[0] else []
        extra = row[1]
        if isinstance(extra, (str, bytes)):
            try:
                extra = json.loads(extra)
            except ValueError:
                extra = {}
        if not isinstance(extra, dict):
            extra = {}
        for key in ("display_name", "name", "full_name", "nickname"):
            if isinstance(extra.get(key), str):
                names.append(extra[key])
        aliases = extra.get("aliases")
        if isinstance(aliases, (list, tuple)):
            names.extend(a for a in aliases if isinstance(a, str))
        names = [n for n in names if n.strip()]
        return owner_name_variants(names)

    async def delete_persona_nodes(
        self, user_id: str, node_ids: Sequence[uuid.UUID], *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Delete these persona facts of ``user_id`` (edges go by FK cascade).

        Only that user's persona facts qualify: the anchor, episodes, domain
        nodes and other users' nodes are never deleted, whatever ids are given.
        Returns the deleted rows (id, node_type, label, summary).
        """
        if not user_id:
            raise ValueError("delete_persona_nodes requires a user_id")
        ids = list(node_ids or [])
        if not ids:
            return []
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = ANY(:types)
              AND id = ANY(:ids)
            RETURNING id, node_type, label, summary, provenance
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql,
                    {"user_id": user_id, "types": list(PERSONA_NODE_TYPES), "ids": ids},
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def forget_threads(
        self, user_id: str, thread_ids: Sequence[str], *, session: Any = None
    ) -> int:
        """Delete the user's persona items learned ONLY from these chats.

        A node whose provenance also cites another chat is kept (it is still
        supported there). Episodes of these chats go too; the user anchor never.
        Edges go with their nodes by FK cascade. Returns the nodes deleted.
        """
        if not user_id:
            raise ValueError("forget_threads requires a user_id")
        threads = [str(t) for t in thread_ids or [] if t]
        if not threads:
            return 0
        sql = text(
            """
            DELETE FROM kg_nodes n
            WHERE n.namespace = CAST('persona' AS kg_namespace)
              AND n.user_id = :user_id
              AND n.node_type <> 'user'
              AND jsonb_typeof(n.provenance->'sources') = 'array'
              AND jsonb_array_length(n.provenance->'sources') > 0
              AND NOT EXISTS (
                  SELECT 1 FROM jsonb_array_elements(n.provenance->'sources') s
                  WHERE NOT (COALESCE(s->>'thread_id', '') = ANY(:threads))
              )
            """
        )
        episodes = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND node_type = :episode AND user_id = :user_id
              AND provenance->>'thread_id' = ANY(:threads)
            """
        )
        async with self.session(session) as s:
            deleted = (
                await s.execute(sql, {"user_id": user_id, "threads": threads})
            ).rowcount
            deleted += (
                await s.execute(
                    episodes,
                    {"episode": EPISODE_NODE_TYPE, "user_id": user_id, "threads": threads},
                )
            ).rowcount
        return int(deleted or 0)

    # -- maintenance ---------------------------------------------------------------

    async def merge_persona_duplicates(
        self, user_id: str, *, dry_run: bool = False, session: Any = None
    ) -> Dict[str, Any]:
        """Merge the user's persona nodes that share type, subject and normalised
        label (casefold, whitespace collapsed). Idempotent.

        Per group the OLDEST node is kept: its provenance gains the others'
        sources (and source URLs, capped like every merge), summaries are merged
        by the usual rule, every edge of a removed node is re-pointed to the kept
        one (a duplicate edge sums its ``evidence_count``; the weight is the one
        that evidence implies, capped at ``EDGE_WEIGHT_MAX``) and the removed
        nodes are deleted. Returns ``{"groups": [...], "removed": n}``; with
        ``dry_run`` nothing is written. The caller invalidates the caches.
        """
        if not user_id:
            raise ValueError("merge_persona_duplicates requires a user_id")
        report: Dict[str, Any] = {"groups": [], "removed": 0}
        async with self.session(session) as s:
            if not dry_run:
                await self.lock_scope("persona", user_id, session=s)
            rows = (
                await s.execute(
                    text(
                        """
                        SELECT id, node_type, label, summary, provenance, created_at
                        FROM kg_nodes
                        WHERE namespace = CAST('persona' AS kg_namespace)
                          AND user_id = :user_id
                          AND node_type = ANY(:types)
                        ORDER BY created_at, id
                        """
                    ),
                    {"user_id": user_id, "types": list(PERSONA_NODE_TYPES)},
                )
            ).mappings().all()
            groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
            for r in rows:
                key = (
                    r["node_type"],
                    subject_key_of(r["provenance"]),
                    normalize_label(r["label"]),
                )
                if key[2]:
                    groups.setdefault(key, []).append(dict(r))
            for (node_type, _subject, _label), members in groups.items():
                if len(members) < 2:
                    continue
                anchor, dups = members[0], members[1:]
                before = await self._group_evidence(s, [m["id"] for m in members])
                entry: Dict[str, Any] = {
                    "label": anchor["label"],
                    "node_type": node_type,
                    "kept": str(anchor["id"]),
                    "removed": [str(d["id"]) for d in dups],
                    "evidence_before": before,
                }
                if not dry_run:
                    await self._merge_group(s, anchor, dups)
                    entry["evidence_after"] = await self._group_evidence(
                        s, [anchor["id"]]
                    )
                report["groups"].append(entry)
                report["removed"] += len(dups)
        return report

    @staticmethod
    async def _group_evidence(session: Any, ids: Sequence[uuid.UUID]) -> List[int]:
        """Best incoming-edge evidence of each node (0 without an anchor edge)."""
        out: List[int] = []
        for node_id in ids:
            value = (
                await session.execute(
                    text(
                        "SELECT COALESCE(MAX(evidence_count), 0) FROM kg_edges "
                        "WHERE target_id = :id"
                    ),
                    {"id": node_id},
                )
            ).scalar()
            out.append(int(value or 0))
        return out

    async def _merge_group(
        self, session: Any, anchor: Dict[str, Any], dups: List[Dict[str, Any]]
    ) -> None:
        prov = dict(anchor.get("provenance") or {})
        summary = anchor.get("summary") or ""
        for dup in dups:
            dprov = dup.get("provenance") or {}
            known = [dict(x) for x in (prov.get("sources") or [])]
            for src in dprov.get("sources") or []:
                if src in known:
                    continue
                new = dict(src)
                # Carry the flags a sighting contributes (speaker, self evidence);
                # the subject of the kept node is never changed by a merge.
                if dprov.get("speaker"):
                    new["speaker"] = dprov["speaker"]
                if dprov.get("self"):
                    new["self"] = dprov["self"]
                prov = merge_node_provenance(prov, new)
                known.append(dict(src))
            for url in dprov.get("source_urls") or []:
                if url not in (prov.get("source_urls") or []):
                    prov["source_urls"] = list(prov.get("source_urls") or []) + [url]
            if dprov.get("self") and not (prov.get("self")):
                prov["self"] = merge_self_provenance(None, dprov["self"])
            summary = _merge_summary(summary, dup.get("summary"))
        for dup in dups:
            await self._repoint_edges(session, anchor["id"], dup["id"])
        await session.execute(
            text(
                "UPDATE kg_nodes SET summary = :summary, "
                "provenance = CAST(:prov AS jsonb), updated_at = now() WHERE id = :id"
            ),
            {"summary": summary, "prov": json.dumps(prov), "id": anchor["id"]},
        )
        await session.execute(
            text("DELETE FROM kg_nodes WHERE id = ANY(:ids)"),
            {"ids": [d["id"] for d in dups]},
        )

    @staticmethod
    async def _repoint_edges(
        session: Any, anchor_id: uuid.UUID, dup_id: uuid.UUID
    ) -> None:
        edges = (
            await session.execute(
                text(
                    "SELECT id, source_id, target_id, relation, evidence_count, "
                    "weight, provenance, last_reinforced_at FROM kg_edges "
                    "WHERE source_id = :d OR target_id = :d ORDER BY id"
                ),
                {"d": dup_id},
            )
        ).mappings().all()
        for e in edges:
            src = anchor_id if e["source_id"] == dup_id else e["source_id"]
            dst = anchor_id if e["target_id"] == dup_id else e["target_id"]
            if src == dst:  # an edge between the duplicates themselves
                await session.execute(
                    text("DELETE FROM kg_edges WHERE id = :id"), {"id": e["id"]}
                )
                continue
            twin = (
                await session.execute(
                    text(
                        "SELECT id, evidence_count, provenance, last_reinforced_at "
                        "FROM kg_edges WHERE source_id = :s AND target_id = :t "
                        "AND relation = :r AND id <> :id"
                    ),
                    {"s": src, "t": dst, "r": e["relation"], "id": e["id"]},
                )
            ).mappings().first()
            if twin is None:
                await session.execute(
                    text(
                        "UPDATE kg_edges SET source_id = :s, target_id = :t "
                        "WHERE id = :id"
                    ),
                    {"s": src, "t": dst, "id": e["id"]},
                )
                continue
            evidence = int(twin["evidence_count"] or 0) + int(e["evidence_count"] or 0)
            weight = min(EDGE_WEIGHT_MAX, 1.0 + EDGE_WEIGHT_STEP * (evidence - 1))
            tprov = dict(twin["provenance"] or {})
            tsources = list(tprov.get("sources") or [])
            for src_entry in (e["provenance"] or {}).get("sources") or []:
                if src_entry not in tsources:
                    tsources.append(src_entry)
            tprov["sources"] = tsources[-SOURCES_CAP:]
            await session.execute(
                text(
                    "UPDATE kg_edges SET evidence_count = :ev, weight = :w, "
                    "provenance = CAST(:prov AS jsonb), "
                    "last_reinforced_at = GREATEST(last_reinforced_at, :lr) "
                    "WHERE id = :id"
                ),
                {
                    "ev": evidence,
                    "w": weight,
                    "prov": json.dumps(tprov),
                    "lr": e["last_reinforced_at"],
                    "id": twin["id"],
                },
            )
            await session.execute(
                text("DELETE FROM kg_edges WHERE id = :id"), {"id": e["id"]}
            )

    # -- private conversation-derived domain nodes -----------------------------

    async def conversation_find(
        self,
        user_id: str,
        *,
        node_id: Optional[uuid.UUID] = None,
        embedding: Optional[Sequence[float]] = None,
        query: Optional[str] = None,
        k: int = 5,
        min_similarity: float = 0.6,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN conversation-derived domain nodes by id, or matching
        ``query`` by meaning or words (no eligibility screen: this is for showing
        and removing what is stored). Never shared nodes or another user's."""
        if not user_id:
            raise ValueError("conversation_find requires a user_id")
        params: Dict[str, Any] = {"user_id": user_id, "k": max(1, k)}
        select = "SELECT id, node_type, label, summary, provenance, updated_at"
        base = """
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id
              AND provenance->>'origin' = 'conversation'
        """
        if node_id is not None:
            params["id"] = node_id
            sql = text(select + base + " AND id = :id")
        else:
            conds = []
            sim = "NULL::double precision"
            text_match = "FALSE"
            if embedding is not None:
                params["embedding"] = vector_literal(embedding)
                params["min_similarity"] = min_similarity
                sim = "1 - (embedding <=> CAST(:embedding AS vector))"
                conds.append(
                    "(embedding IS NOT NULL AND "
                    "1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity)"
                )
            q = " ".join((query or "").split())
            if len(q) >= 3:
                params["pat"] = (
                    "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                )
                text_match = "(label ILIKE :pat ESCAPE '\\' OR summary ILIKE :pat ESCAPE '\\')"
                conds.append(text_match)
            if not conds:
                return []
            sql = text(
                f"{select}, {sim} AS similarity, {text_match} AS text_match {base} "
                f"AND ({' OR '.join(conds)}) "
                "ORDER BY similarity DESC NULLS LAST, updated_at DESC LIMIT :k"
            )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def delete_conversation_nodes(
        self, user_id: str, node_ids: Sequence[uuid.UUID], *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Delete these conversation-derived domain nodes of ``user_id`` (edges go
        by FK cascade). Shared nodes and other users' nodes never qualify,
        whatever ids are given. Returns the deleted rows."""
        if not user_id:
            raise ValueError("delete_conversation_nodes requires a user_id")
        ids = list(node_ids or [])
        if not ids:
            return []
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id
              AND provenance->>'origin' = 'conversation'
              AND id = ANY(:ids)
            RETURNING id, node_type, label, summary, provenance
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"user_id": user_id, "ids": ids})).mappings().all()
        return [dict(r) for r in rows]

    async def delete_conversation_knowledge(
        self, user_id: str, *, session: Any = None
    ) -> int:
        """Delete every conversation-derived domain node of ``user_id`` (user
        deletion). Shared domain nodes are never touched."""
        if not user_id:
            raise ValueError("delete_conversation_knowledge requires a user_id")
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id
              AND provenance->>'origin' = 'conversation'
            """
        )
        async with self.session(session) as s:
            return int((await s.execute(sql, {"user_id": user_id})).rowcount or 0)

    async def delete_conversation_for_threads(
        self, thread_ids: Sequence[str], *, session: Any = None
    ) -> int:
        """Delete conversation-derived domain nodes learned ONLY from these chats
        (same rule as notes about third parties; chat ids are unique, so any
        user's). Survivors drop the purged chats from their sources."""
        threads = [str(t) for t in thread_ids or [] if t]
        if not threads:
            return 0
        sql = text(
            """
            DELETE FROM kg_nodes n
            WHERE n.namespace = CAST('domain' AS kg_namespace)
              AND n.user_id IS NOT NULL
              AND n.provenance->>'origin' = 'conversation'
              AND jsonb_typeof(n.provenance->'sources') = 'array'
              AND jsonb_array_length(n.provenance->'sources') > 0
              AND NOT EXISTS (
                  SELECT 1 FROM jsonb_array_elements(n.provenance->'sources') s
                  WHERE NOT (COALESCE(s->>'thread_id', '') = ANY(:threads))
              )
            """
        )
        prune = text(
            """
            UPDATE kg_nodes n
            SET provenance = jsonb_set(
                n.provenance, '{sources}',
                COALESCE((
                    SELECT jsonb_agg(s) FROM jsonb_array_elements(
                        n.provenance->'sources') s
                    WHERE NOT (COALESCE(s->>'thread_id', '') = ANY(:threads))
                ), '[]'::jsonb))
            WHERE n.namespace = CAST('domain' AS kg_namespace)
              AND n.user_id IS NOT NULL
              AND n.provenance->>'origin' = 'conversation'
              AND jsonb_typeof(n.provenance->'sources') = 'array'
            """
        )
        # The top-level thread_id / checkpoint_id / snippet mirror the FIRST
        # sighting; a survivor must not keep a purged chat's. They are re-pointed
        # at the newest remaining source (removed when none remains).
        repoint = text(
            """
            UPDATE kg_nodes n
            SET provenance = (n.provenance - 'thread_id' - 'checkpoint_id' - 'snippet')
                || COALESCE((
                    SELECT jsonb_build_object(
                        'thread_id', t.s->'thread_id',
                        'checkpoint_id', t.s->'checkpoint_id',
                        'snippet', COALESCE(t.s->'snippet', '""'::jsonb))
                    FROM jsonb_array_elements(n.provenance->'sources')
                         WITH ORDINALITY AS t(s, o)
                    ORDER BY t.o DESC LIMIT 1
                ), '{}'::jsonb)
            WHERE n.namespace = CAST('domain' AS kg_namespace)
              AND n.user_id IS NOT NULL
              AND n.provenance->>'origin' = 'conversation'
              AND jsonb_typeof(n.provenance->'sources') = 'array'
              AND n.provenance->>'thread_id' = ANY(:threads)
            """
        )
        async with self.session(session) as s:
            deleted = int((await s.execute(sql, {"threads": threads})).rowcount or 0)
            await s.execute(prune, {"threads": threads})
            await s.execute(repoint, {"threads": threads})
            return deleted

    async def count_conversation_nodes(
        self, user_id: str, *, session: Any = None
    ) -> int:
        """How many private conversation-derived domain nodes ``user_id`` holds."""
        if not user_id:
            return 0
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('domain' AS kg_namespace) "
                            "AND user_id = :user_id "
                            "AND provenance->>'origin' = 'conversation'"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar()
                or 0
            )

    async def threads_tainted(
        self, thread_ids: Sequence[str], *, session: Any = None
    ) -> bool:
        """True when ANY of these threads ever carried an MCP-sourced turn
        (Postgres marker or the Redis fallback key, like the compiler checks).
        Raises when a marker cannot be read (callers fail closed)."""
        threads = [str(t) for t in thread_ids or [] if t]
        if not threads:
            return False
        return bool(await self._tainted_threads_among(threads, session=session))

    async def set_embedding(
        self, node_id: uuid.UUID, embedding: Sequence[float], session: Any = None
    ) -> None:
        async with self.session(session) as s:
            await s.execute(
                text(
                    "UPDATE kg_nodes SET embedding = CAST(:embedding AS vector) "
                    "WHERE id = :id"
                ),
                {"embedding": vector_literal(embedding), "id": node_id},
            )

    # -- edges --------------------------------------------------------------

    async def upsert_edge(
        self,
        source_id: uuid.UUID,
        target_id: uuid.UUID,
        namespace: str,
        relation: str,
        provenance: Dict[str, Any],
        *,
        initial_evidence: int = 1,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Create an edge or reinforce an existing one (weight/evidence).

        ``initial_evidence`` > 1 is for statements that need no corroboration
        (the user said it): a new edge starts with that evidence and weight, and
        an existing one is lifted to at least that.
        """
        initial_evidence = max(1, int(initial_evidence))
        initial_weight = min(
            EDGE_WEIGHT_MAX, 1.0 + EDGE_WEIGHT_STEP * (initial_evidence - 1)
        )
        sql = text(
            """
            INSERT INTO kg_edges
                (source_id, target_id, namespace, relation, provenance,
                 evidence_count, weight)
            VALUES
                (:source_id, :target_id, CAST(:namespace AS kg_namespace), :relation,
                 jsonb_build_object('sources', jsonb_build_array(CAST(:entry AS jsonb)))
                 || CAST(:entry AS jsonb),
                 :initial_evidence, :initial_weight)
            ON CONFLICT (source_id, target_id, relation) DO UPDATE SET
                evidence_count = GREATEST(
                    kg_edges.evidence_count + 1, :initial_evidence
                ),
                weight = LEAST(
                    GREATEST(kg_edges.weight + :step, :initial_weight), :max_weight
                ),
                last_reinforced_at = now(),
                provenance = jsonb_set(
                    kg_edges.provenance,
                    '{sources}',
                    (
                        SELECT COALESCE(jsonb_agg(s.e ORDER BY s.n), '[]'::jsonb)
                        FROM (
                            SELECT t.e, t.n
                            FROM jsonb_array_elements(
                                COALESCE(kg_edges.provenance->'sources', '[]'::jsonb)
                                || jsonb_build_array(CAST(:entry AS jsonb))
                            ) WITH ORDINALITY AS t(e, n)
                            ORDER BY t.n DESC
                            LIMIT :sources_cap
                        ) s
                    )
                )
            RETURNING id, evidence_count, weight, (xmax = 0) AS created
            """
        )
        params = {
            "source_id": source_id,
            "target_id": target_id,
            "namespace": namespace,
            "relation": relation,
            "entry": json.dumps(provenance),
            "step": EDGE_WEIGHT_STEP,
            "max_weight": EDGE_WEIGHT_MAX,
            "initial_evidence": initial_evidence,
            "initial_weight": initial_weight,
            "sources_cap": SOURCES_CAP,
        }
        async with self.session(session) as s:
            row = (await s.execute(sql, params)).mappings().one()
        return {
            "id": row["id"],
            "created": bool(row["created"]),
            "evidence_count": row["evidence_count"],
            "weight": row["weight"],
        }

    # -- reads for prompts ----------------------------------------------------

    async def active_persona(
        self,
        user_id: str,
        *,
        min_evidence: Optional[int] = None,
        limit: int = 20,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Persona nodes the user is linked to with enough evidence, by decayed weight.

        Inferred items need ``persona_min_evidence()``; explicit statements are
        stored with that much evidence, so the one gate covers both.
        """
        if min_evidence is None:
            min_evidence = persona_min_evidence()
        sql = text(
            """
            SELECT n.id, n.node_type, n.label, n.summary, e.relation,
                   e.evidence_count,
                   e.weight * EXP(
                       -1.0 * CAST(:decay_rate AS double precision)
                       * CAST(EXTRACT(EPOCH FROM (now() - e.last_reinforced_at))
                              AS double precision) / 86400.0
                   ) AS score
            FROM kg_edges e
            JOIN kg_nodes a ON a.id = e.source_id
                AND a.namespace = CAST('persona' AS kg_namespace)
                AND a.node_type = 'user'
                AND a.user_id = :user_id
            JOIN kg_nodes n ON n.id = e.target_id
                AND n.user_id = :user_id
                AND COALESCE(n.provenance->'subject'->>'key', '') = ''
            WHERE e.namespace = CAST('persona' AS kg_namespace)
              AND e.evidence_count >= :min_evidence
            ORDER BY score DESC
            LIMIT :limit
            """
        )
        params = {
            "user_id": user_id,
            "min_evidence": min_evidence,
            "limit": limit,
            "decay_rate": decay_rate,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def persona_search(
        self,
        user_id: str,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        min_evidence: Optional[int] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's own persona nodes most similar to ``embedding`` (same gate
        as ``active_persona``; never another user's)."""
        if not user_id:
            raise ValueError("persona_search requires a user_id")
        if min_evidence is None:
            min_evidence = persona_min_evidence()
        sql = text(
            """
            SELECT n.id, n.node_type, n.label, n.summary, e.relation,
                   e.evidence_count,
                   1 - (n.embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_edges e
            JOIN kg_nodes a ON a.id = e.source_id
                AND a.namespace = CAST('persona' AS kg_namespace)
                AND a.node_type = 'user'
                AND a.user_id = :user_id
            JOIN kg_nodes n ON n.id = e.target_id
                AND n.user_id = :user_id
                AND n.embedding IS NOT NULL
                AND COALESCE(n.provenance->'subject'->>'key', '') = ''
            WHERE e.namespace = CAST('persona' AS kg_namespace)
              AND e.evidence_count >= :min_evidence
              AND 1 - (n.embedding <=> CAST(:embedding AS vector)) >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :k
            """
        )
        params = {
            "user_id": user_id,
            "embedding": vector_literal(embedding),
            "min_evidence": min_evidence,
            "min_similarity": min_similarity,
            "k": k,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    # -- episodes (per-chat rolling summaries, persona namespace) --------------

    async def get_episode(
        self, user_id: str, thread_id: str, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """The user's episode for one chat (thread), or None."""
        if not user_id or not thread_id:
            return None
        sql = text(
            """
            SELECT id, label, summary, provenance, created_at, updated_at
            FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND node_type = :episode AND user_id = :user_id
              AND provenance->>'thread_id' = :thread_id
            LIMIT 1
            """
        )
        async with self.session(session) as s:
            row = (
                (
                    await s.execute(
                        sql,
                        {
                            "episode": EPISODE_NODE_TYPE,
                            "user_id": user_id,
                            "thread_id": thread_id,
                        },
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def upsert_episode(
        self,
        user_id: str,
        thread_id: str,
        title: str,
        summary: str,
        embedding: Sequence[float],
        provenance: Dict[str, Any],
        *,
        session: Any = None,
    ) -> Tuple[uuid.UUID, bool]:
        """Create or replace the one episode of ``thread_id``. (id, created).

        The caller must hold ``lock_scope('persona', user_id)``. Provenance keeps
        ``thread_id``, ``started_at`` (first compile) and ``last_at`` (latest).
        """
        _check_scope("persona", user_id)
        async with self.session(session) as s:
            existing = await self.get_episode(user_id, thread_id, session=s)
            prov = dict(provenance or {})
            prov["thread_id"] = thread_id
            if existing:
                old = existing.get("provenance") or {}
                prov["started_at"] = old.get("started_at") or prov.get("last_at")
                await s.execute(
                    text(
                        """
                        UPDATE kg_nodes
                        SET label = :label, summary = :summary,
                            embedding = CAST(:embedding AS vector),
                            provenance = CAST(:provenance AS jsonb),
                            updated_at = now()
                        WHERE id = :id
                        """
                    ),
                    {
                        "label": title,
                        "summary": (summary or "")[:SUMMARY_CAP],
                        "embedding": vector_literal(embedding),
                        "provenance": json.dumps(prov),
                        "id": existing["id"],
                    },
                )
                return existing["id"], False
            prov.setdefault("started_at", prov.get("last_at"))
            node_id = await self.insert_node(
                "persona",
                EPISODE_NODE_TYPE,
                title,
                summary,
                embedding,
                prov,
                user_id=user_id,
                session=s,
            )
            return node_id, True

    async def search_episodes(
        self,
        user_id: str,
        embedding: Optional[Sequence[float]] = None,
        *,
        k: int = 3,
        min_similarity: float = 0.0,
        exclude_thread_id: Optional[str] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's episodes: most similar to ``embedding``, or (without one)
        the most recent. ``exclude_thread_id`` drops the current chat."""
        if not user_id:
            raise ValueError("search_episodes requires a user_id")
        params: Dict[str, Any] = {
            "user_id": user_id,
            "episode": EPISODE_NODE_TYPE,
            "k": k,
            "exclude": exclude_thread_id,
        }
        if embedding is not None:
            params["embedding"] = vector_literal(embedding)
            params["min_similarity"] = min_similarity
            select = (
                "1 - (embedding <=> CAST(:embedding AS vector)) AS similarity"
            )
            where = (
                "AND embedding IS NOT NULL "
                "AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity"
            )
            order = "similarity DESC"
        else:
            select = "NULL::float AS similarity"
            where = ""
            order = "updated_at DESC"
        sql = text(
            f"""
            SELECT id, label, summary, provenance, created_at, updated_at,
                   {select}
            FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND node_type = :episode AND user_id = :user_id
              AND (CAST(:exclude AS text) IS NULL
                   OR provenance->>'thread_id' <> CAST(:exclude AS text))
              {where}
            ORDER BY {order}
            LIMIT :k
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def delete_episodes_for_thread(
        self, thread_id: str, *, session: Any = None
    ) -> int:
        """Delete the episode(s) summarising a (deleted) chat. Returns the count."""
        if not thread_id:
            return 0
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('persona' AS kg_namespace)
              AND node_type = :episode
              AND provenance->>'thread_id' = :thread_id
            """
        )
        async with self.session(session) as s:
            result = await s.execute(
                sql, {"episode": EPISODE_NODE_TYPE, "thread_id": thread_id}
            )
            return int(result.rowcount or 0)

    async def _tainted_threads_among(
        self, thread_ids: Sequence[str], *, session: Any = None
    ) -> set:
        """Which of these threads ever carried an MCP-sourced turn: the durable
        Postgres marker PLUS the Redis fallback key the orchestrator writes when
        Postgres was unavailable (the same two places the compiler consults).
        Raises when either cannot be read (callers fail closed)."""
        threads = sorted({str(t) for t in thread_ids or [] if t})
        if not threads:
            return set()
        from knowledge_graph.self_model import SELF_TAINT_KEY_PREFIX

        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT thread_id FROM kg_self_tainted_threads "
                        "WHERE thread_id = ANY(:threads)"
                    ),
                    {"threads": threads},
                )
            ).all()
        tainted = {str(r[0]) for r in rows}
        client = self._redis_client
        if client is None:
            from commands.bus_config import get_redis_client

            client = get_redis_client()
        keys = [f"{SELF_TAINT_KEY_PREFIX}{t}" for t in threads]
        values = await asyncio.to_thread(client.mget, keys)
        tainted.update(t for t, v in zip(threads, values) if v)
        return tainted

    async def _drop_tainted_private(
        self, nodes: List[Dict[str, Any]], *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Remove conversation-derived nodes whose source threads are tainted
        (Postgres marker or Redis fallback). Fails closed: if the markers cannot
        be read every conversation-derived node is removed."""

        def threads_of(n: Dict[str, Any]) -> List[str]:
            prov = n.get("provenance")
            if not is_conversation_provenance(prov):
                return []
            return [
                str(x["thread_id"])
                for x in (prov.get("sources") or [])
                if isinstance(x, dict) and x.get("thread_id")
            ]

        private = [n for n in nodes if is_conversation_provenance(n.get("provenance"))]
        if not private:
            return nodes
        try:
            tainted = await self._tainted_threads_among(
                [t for n in private for t in threads_of(n)], session=session
            )
        except Exception:
            logger.warning("Taint check failed; hiding private notes", exc_info=True)
            return [n for n in nodes if n not in private]
        return [
            n
            for n in nodes
            if n not in private or not any(t in tainted for t in threads_of(n))
        ]

    async def domain_context(
        self,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        user_id: Optional[str] = None,
        origin: Optional[str] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Top-k domain nodes by similarity, each with up to 5 one-hop neighbours.

        Visibility: shared nodes (``user_id IS NULL``) always; with ``user_id``
        also THAT user's private conversation-derived nodes, never another
        user's. ``origin="cited"`` keeps only nodes that are not
        conversation-derived (the shared, source-backed ones), ``"conversation"``
        only the caller's private ones (empty without a ``user_id``); ``None``
        both. Private nodes from a thread that ever carried an MCP-sourced turn
        are not eligible, and private text that fails the instruction-injection
        screen is never returned. Neighbours obey the same visibility.
        """
        conversation_only = origin == "conversation"
        if conversation_only and not user_id:
            return []
        scope = "(user_id IS NULL OR user_id = :user_id)" if user_id else "user_id IS NULL"
        origin_sql = {
            "cited": "AND COALESCE(provenance->>'origin', '') <> 'conversation'",
            "conversation": "AND COALESCE(provenance->>'origin', '') = 'conversation'",
        }.get(origin or "", "")
        top_sql = text(
            f"""
            SELECT id, node_type, label, summary, provenance, user_id,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND {scope}
              {origin_sql}
              AND (COALESCE(provenance->>'origin', '') <> 'conversation'
                   OR {_NOT_TAINTED_SQL})
              AND embedding IS NOT NULL
              AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :limit
            """
        )
        neighbor_scope = (
            "(n.user_id IS NULL OR (n.user_id = :user_id "
            "AND u.node_id = ANY(CAST(:private_ids AS uuid[]))))"
            if user_id
            else "n.user_id IS NULL"
        )
        neighbor_sql = text(
            f"""
            SELECT node_id, relation, direction, node_type, label, summary,
                   provenance, relevance FROM (
                SELECT u.node_id, u.relation, u.direction, n.node_type, n.label,
                       n.summary, n.provenance, rel.relevance,
                       ROW_NUMBER() OVER (
                           PARTITION BY u.node_id
                           ORDER BY rel.relevance DESC, u.last_reinforced_at DESC,
                                    n.label
                       ) AS rn
                FROM (
                    SELECT source_id AS node_id, target_id AS other_id, relation,
                           'out' AS direction, weight, last_reinforced_at
                    FROM kg_edges
                    WHERE namespace = CAST('domain' AS kg_namespace)
                      AND source_id = ANY(CAST(:ids AS uuid[]))
                    UNION ALL
                    SELECT target_id AS node_id, source_id AS other_id, relation,
                           'in' AS direction, weight, last_reinforced_at
                    FROM kg_edges
                    WHERE namespace = CAST('domain' AS kg_namespace)
                      AND target_id = ANY(CAST(:ids AS uuid[]))
                ) u
                JOIN kg_nodes n ON n.id = u.other_id
                JOIN kg_nodes a ON a.id = u.node_id
                CROSS JOIN LATERAL (
                    SELECT {_relevance.relevance_sql("u", "a", "n")} AS relevance
                ) rel
                WHERE {neighbor_scope}
                  AND rel.relevance >= :min_relevance
            ) ranked
            WHERE rn <= 5
            ORDER BY node_id, rn
            """
        )
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding),
            "min_similarity": min_similarity,
            "min_relevance": _relevance.min_edge_relevance(),
            # Private rows are screened after the query: over-fetch a little.
            "limit": k if origin == "cited" or not user_id else k * 3,
        }
        if user_id:
            params["user_id"] = user_id
        async with self.session(session) as s:
            tops = [dict(r) for r in (await s.execute(top_sql, params)).mappings().all()]
            tops = [
                n
                for n in tops
                if not is_conversation_provenance(n.get("provenance"))
                or (
                    n.get("user_id") == user_id
                    and conversation_text_is_safe(n.get("label"), n.get("summary"))
                )
            ]
            tops = (await self._drop_tainted_private(tops, session=s))[:k]
            for node in tops:
                node["neighbors"] = []
            if tops:
                by_id = {n["id"]: n for n in tops}
                # Private neighbours only hang off a PRIVATE (conversation) hit,
                # where the taint and injection screens below apply; the
                # neighbours of a cited (shared) hit are shared nodes only.
                nparams: Dict[str, Any] = {
                    "ids": [str(i) for i in by_id],
                    "min_relevance": params["min_relevance"],
                }
                if user_id:
                    nparams["user_id"] = user_id
                    nparams["private_ids"] = [
                        str(i)
                        for i, n in by_id.items()
                        if is_conversation_provenance(n.get("provenance"))
                    ]
                rows = [
                    dict(r)
                    for r in (await s.execute(neighbor_sql, nparams)).mappings()
                ]
                rows = [
                    r
                    for r in rows
                    if not is_conversation_provenance(r.get("provenance"))
                    or conversation_text_is_safe(r.get("label"), r.get("summary"))
                ]
                rows = await self._drop_tainted_private(rows, session=s)
                for r in rows:
                    by_id[r["node_id"]]["neighbors"].append(
                        {
                            "relation": r["relation"],
                            "direction": r["direction"],
                            "node_type": r["node_type"],
                            "label": r["label"],
                            "summary": r["summary"],
                            "relevance": round(float(r["relevance"] or 0.0), 4),
                        }
                    )
        return tops

    async def find_gaps(
        self,
        node_ids: Sequence[uuid.UUID],
        *,
        low: float = 0.75,
        high: float = 0.88,
        limit: int = 2,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Unlinked, not-yet-bridged domain pairs in the similarity band."""
        if not node_ids:
            return []
        sql = text(
            """
            SELECT * FROM (
                SELECT a.id AS a_id, a.label AS a_label, a.summary AS a_summary,
                       b.id AS b_id, b.label AS b_label, b.summary AS b_summary,
                       1 - (a.embedding <=> b.embedding) AS similarity
                FROM kg_nodes a
                JOIN kg_nodes b ON b.id <> a.id
                WHERE a.id = ANY(CAST(:ids AS uuid[]))
                  AND a.namespace = CAST('domain' AS kg_namespace)
                  AND b.namespace = CAST('domain' AS kg_namespace)
                  AND a.user_id IS NULL AND b.user_id IS NULL
                  AND a.embedding IS NOT NULL AND b.embedding IS NOT NULL
                  AND a.node_type IN ('concept', 'fact')
                  AND b.node_type IN ('concept', 'fact')
                  AND (NOT (b.id = ANY(CAST(:ids AS uuid[]))) OR a.id < b.id)
                  AND NOT EXISTS (
                      SELECT 1 FROM kg_edges e
                      WHERE (e.source_id = a.id AND e.target_id = b.id)
                         OR (e.source_id = b.id AND e.target_id = a.id)
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM kg_edges e1
                      JOIN kg_edges e2 ON e2.source_id = e1.source_id
                      JOIN kg_nodes p ON p.id = e1.source_id
                      WHERE p.node_type = 'proposal'
                        AND e1.relation = 'BRIDGES_GAP'
                        AND e2.relation = 'BRIDGES_GAP'
                        AND e1.target_id = a.id
                        AND e2.target_id = b.id
                  )
            ) pairs
            WHERE similarity BETWEEN :low AND :high
            ORDER BY similarity DESC
            LIMIT :limit
            """
        )
        params = {
            "ids": [str(i) for i in node_ids],
            "low": low,
            "high": high,
            "limit": limit,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [
            {
                "a": {
                    "id": r["a_id"],
                    "label": r["a_label"],
                    "summary": r["a_summary"],
                },
                "b": {
                    "id": r["b_id"],
                    "label": r["b_label"],
                    "summary": r["b_summary"],
                },
                "similarity": r["similarity"],
            }
            for r in rows
        ]


    # -- self namespace (Sparky's model of itself, global) -----------------------

    async def self_gate_context(self, *, session: Any = None) -> Dict[str, Any]:
        """Who counts as admin, which users exist and how many (for the self gate).

        Only active users count (a deleted or deactivated user is neither an
        authority nor a source of evidence). ``total_users`` is None when it
        cannot be read: the gate then fails closed.
        """
        try:
            async with self.session(session) as s:
                admins = {
                    r[0]
                    for r in (
                        await s.execute(
                            text(
                                "SELECT DISTINCT r.user_id FROM user_roles r "
                                "JOIN users u ON u.id = r.user_id "
                                "WHERE r.role = 'admin' AND u.is_active"
                            )
                        )
                    ).all()
                }
                user_ids = {
                    r[0]
                    for r in (
                        await s.execute(text("SELECT id FROM users WHERE is_active"))
                    ).all()
                }
            return {
                "admin_ids": admins,
                "user_ids": user_ids,
                "total_users": len(user_ids),
            }
        except Exception:
            logger.warning("Could not read users/roles for the self gate", exc_info=True)
            return {"admin_ids": set(), "user_ids": set(), "total_users": None}

    async def user_is_admin(self, user_id: Optional[str], *, session: Any = None) -> bool:
        if not user_id:
            return False
        ctx = await self.self_gate_context(session=session)
        return user_id in ctx["admin_ids"]

    async def count_self_nodes(self, *, session: Any = None) -> int:
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('self' AS kg_namespace)"
                        )
                    )
                ).scalar()
                or 0
            )

    async def list_self(
        self,
        *,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Every self node with its evidence summary and ``active`` flag.

        Sorted for display: active first (lessons first, then decayed score),
        then pending ones by recency. ``score`` decays with the node's age since
        its last update (``decay_rate`` per day), like the persona query.
        """
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance, created_at, updated_at,
                   EXP(
                       -1.0 * CAST(:decay_rate AS double precision)
                       * CAST(EXTRACT(EPOCH FROM (now() - updated_at))
                              AS double precision) / 86400.0
                   ) AS score
            FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND user_id IS NULL
              AND node_type = ANY(:types)
            """
        )
        async with self.session(session) as s:
            rows = [
                dict(r)
                for r in (
                    await s.execute(
                        sql, {"decay_rate": decay_rate, "types": list(SELF_NODE_TYPES)}
                    )
                )
                .mappings()
                .all()
            ]
            ctx = await self.self_gate_context(session=s)
        need = self_min_evidence()
        for row in rows:
            prov = row.get("provenance") or {}
            ev = evidence_summary(prov, ctx["admin_ids"], ctx["user_ids"])
            section = prov.get("self") or {}
            row["evidence_count"] = ev["threads"]
            row["as_of"] = section.get("as_of")
            row["verified"] = bool(section.get("verified"))
            row["safe"] = is_safe_self_text(row.get("label"), row.get("summary"))
            row["active"] = row["safe"] and evaluate_gate(
                prov,
                admin_ids=ctx["admin_ids"],
                total_users=ctx["total_users"],
                min_evidence=need,
                user_ids=ctx["user_ids"],
            )
        active = sort_active([r for r in rows if r["active"]])
        pending = sorted(
            [r for r in rows if not r["active"]],
            key=lambda r: r["updated_at"],
            reverse=True,
        )
        return active + pending

    async def active_self(
        self,
        *,
        limit: int = 12,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """ACTIVE self nodes (see ``self_model.evaluate_gate``), lessons first,
        then by decayed weight, at most ``limit``. Rows that fail the safety
        screen are never returned, whatever is stored."""
        rows = await self.list_self(decay_rate=decay_rate, session=session)
        return [r for r in rows if r["active"]][: max(0, limit)]

    async def mark_thread_tainted(
        self, thread_id: str, source: str = "mcp", *, session: Any = None
    ) -> None:
        """Durably record that a thread carried an untrusted (MCP-sourced) turn.

        Raises on failure: the caller must then block self writes itself.
        """
        async with self.session(session) as s:
            await s.execute(
                text(
                    "INSERT INTO kg_self_tainted_threads (thread_id, source) "
                    "VALUES (:t, :src) ON CONFLICT (thread_id) DO NOTHING"
                ),
                {"t": thread_id, "src": source},
            )

    async def thread_tainted(self, thread_id: str, *, session: Any = None) -> bool:
        """True when the thread ever carried an MCP-sourced turn. Raises when the
        marker cannot be read: callers must treat that as tainted."""
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT 1 FROM kg_self_tainted_threads WHERE thread_id = :t"
                    ),
                    {"t": thread_id},
                )
            ).first()
        return row is not None

    async def delete_self_node(
        self, node_id: uuid.UUID, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Delete one self node (admin action). Returns the deleted row or None."""
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND id = :id AND node_type = ANY(:types)
            RETURNING id, node_type, label, summary
            """
        )
        async with self.session(session) as s:
            row = (
                (await s.execute(sql, {"id": node_id, "types": list(SELF_NODE_TYPES)}))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def find_self(
        self,
        *,
        node_id: Optional[uuid.UUID] = None,
        embedding: Optional[Sequence[float]] = None,
        query: Optional[str] = None,
        k: int = 5,
        min_similarity: float = 0.6,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Self nodes by id, or matching ``query`` by meaning or by words (all of
        them, active or pending: for removing and showing what is stored)."""
        params: Dict[str, Any] = {"types": list(SELF_NODE_TYPES), "k": max(1, k)}
        select = "SELECT id, node_type, label, summary, updated_at"
        base = """
            FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND user_id IS NULL AND node_type = ANY(:types)
        """
        if node_id is not None:
            params["id"] = node_id
            sql = text(select + base + " AND id = :id")
        else:
            conds = []
            sim = "NULL::double precision"
            text_match = "FALSE"
            if embedding is not None:
                params["embedding"] = vector_literal(embedding)
                params["min_similarity"] = min_similarity
                sim = "1 - (embedding <=> CAST(:embedding AS vector))"
                conds.append(
                    "(embedding IS NOT NULL AND "
                    "1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity)"
                )
            q = " ".join((query or "").split())
            if len(q) >= 3:
                params["pat"] = (
                    "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                )
                text_match = "(label ILIKE :pat ESCAPE '\\' OR summary ILIKE :pat ESCAPE '\\')"
                conds.append(text_match)
            if not conds:
                return []
            sql = text(
                f"{select}, {sim} AS similarity, {text_match} AS text_match {base} "
                f"AND ({' OR '.join(conds)}) "
                "ORDER BY similarity DESC NULLS LAST, updated_at DESC LIMIT :k"
            )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def search_self(
        self,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.5,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Self nodes close to ``embedding`` with their ``active`` / evidence
        fields (pending ones included, so the caller can label them)."""
        found = await self.find_self(
            embedding=embedding, k=k, min_similarity=min_similarity, session=session
        )
        if not found:
            return []
        by_id = {r["id"]: r for r in await self.list_self(session=session)}
        out = []
        for row in found:
            full = by_id.get(row["id"])
            if full:
                out.append({**full, "similarity": row.get("similarity")})
        return out
