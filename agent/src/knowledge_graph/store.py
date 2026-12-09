"""SQL access layer for the two-namespace knowledge graph (kg_nodes / kg_edges).

All SQL uses bound parameters. Every method accepts an optional ``session`` so a
caller (the compiler) can run many operations in ONE transaction; with
``session=None`` the method opens, commits and closes its own.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from knowledge_graph import claims as _claims
from knowledge_graph import document_catalog as _document_catalog
from knowledge_graph import kg_types as _kg_types
from knowledge_graph import relevance as _relevance
from knowledge_graph.chat_store import ChatPassagesMixin
from knowledge_graph.team_notes import TeamNotesMixin
from knowledge_graph.summaries import adds_information
from knowledge_graph.schema import (
    ABOUT_RELATION,
    ENTITY_NODE_TYPE,
    EPISODE_NODE_TYPE,
    ORIGIN_CONVERSATION,
    PERSONA_NODE_TYPES,
    SAID_BY_KEY,
    conversation_text_is_safe,
    is_conversation_provenance,
    normalize_label,
    owner_name_variants,
    subject_key_of,
)
from knowledge_graph.self_model import (
    MAX_LINK_NOTE_CHARS,
    is_safe_note_text,
    SELF_LINK_RELATIONS,
    SYMMETRIC_LINK_RELATIONS,
    canonical_link_ends,
    REASON_SCREEN,
    REFLECTION_TYPES,
    SELF_NODE_TYPES,
    STATUS_ACTIVE,
    STATUS_HIDDEN,
    STATUS_PENDING,
    STATUS_RETIRED,
    can_retire,
    evaluate_gate,
    evidence_summary,
    is_retired,
    is_safe_self_text,
    retired_info,
    sighting_chats,
    sighting_dates,
    merge_self_provenance,
    delegate_told_by,
    origin_label,
    pending_reason,
    same_view_guard,
    provenance_chats,
    self_chat_of,
    self_dup_threshold,
    self_same_chat_merge,
    self_min_evidence,
    self_text_hash,
    sort_active,
    text_is_entitled,
    text_may_be_replaced,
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


def _json_object(value: Any) -> Optional[Dict[str, Any]]:
    """A JSON object from a driver value (a dict, or its JSON text); else None."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None



# -- team sharing of documents (migration 030) --------------------------------------------
# A document is a kg_nodes row of its uploader (``user_id``); it is SHARED when its
# ``provenance.collection_id`` names a collection with a ``team_id``. Visibility is computed
# at query time from the CURRENT ``team_members`` rows, so a removed member loses access with
# their next query. Plans and chat attachments are never shared (they cannot be moved into a
# team collection). All fragments use the ``:user_id`` parameter.
_TEAM_COLLS = (
    "SELECT CAST(tc.id AS text) FROM document_collections tc "
    "JOIN team_members tm ON tm.team_id = tc.team_id WHERE tm.user_id = :user_id"
)
_ANY_TEAM_COLL = (
    "SELECT CAST(ac.id AS text) FROM document_collections ac WHERE ac.team_id IS NOT NULL"
)


def _doc_visible(p: str = "") -> str:
    """SQL condition: the document row (columns prefixed ``p``) is one ``:user_id`` may read:
    one in a collection of a team they belong to, or their own that is not in any team
    collection (an uploader who left a team no longer reaches what they shared with it)."""
    return (
        f"({p}provenance->>'collection_id' IN ({_TEAM_COLLS}) "
        f"OR ({p}user_id = :user_id "
        f"AND COALESCE({p}provenance->>'collection_id', '') NOT IN ({_ANY_TEAM_COLL})))"
    )



# public name for readers outside the store (the Brain map)
doc_visible_sql = _doc_visible

# coarse chunk filter (the exact check is the document EXISTS of ``_DOC_IN_COLLECTION``): the
# chunk is the caller's, or belongs to a document in one of their teams' collections
_CHUNK_OWNER = (
    "(user_id = :user_id OR provenance->>'doc_id' IN ("
    "SELECT CAST(td.id AS text) FROM kg_nodes td WHERE td.node_type = 'document' "
    f"AND td.provenance->>'collection_id' IN ({_TEAM_COLLS})))"
)

# team and uploader of a document row of the unaliased ``kg_nodes``
_TEAM_COLS = """
                   (SELECT tc.team_id FROM document_collections tc
                    WHERE CAST(tc.id AS text) = kg_nodes.provenance->>'collection_id') AS team_id,
                   (SELECT t.name FROM document_collections tc JOIN teams t ON t.id = tc.team_id
                    WHERE CAST(tc.id AS text) = kg_nodes.provenance->>'collection_id') AS team_name,
                   (SELECT u.username FROM users u WHERE u.id = kg_nodes.user_id) AS uploader,
                   kg_nodes.user_id AS owner_id
"""

_DOC_FULL_SELECT = """
            SELECT id, label AS filename,
                   COALESCE((provenance->>'chunks')::int, 0) AS chunks,
                   COALESCE((provenance->>'chars')::int, 0) AS chars,
                   COALESCE(provenance->>'uploaded_at', created_at::text) AS uploaded_at,
                   COALESCE(provenance->>'source', 'uploaded') AS source,
                   CASE WHEN COALESCE(provenance->>'source', 'uploaded') = 'generated'
                        THEN COALESCE((provenance->>'reviewed')::boolean, false) END AS reviewed,
                   provenance->>'chat_id' AS chat_id,
                   COALESCE(provenance->'chat_ids', '[]'::jsonb) AS chat_ids,
                   provenance->>'kind' AS kind,
                   provenance->>'title' AS title,
                   provenance->>'goal' AS goal,
                   provenance->>'plan_status' AS plan_status,
                   provenance->'steps' AS steps,
                   provenance->>'active_chat_id' AS active_chat_id,
                   CASE WHEN provenance->>'source' = 'chat_upload'
                        THEN COALESCE((provenance->>'kept')::boolean, false) END AS kept,
                   NULLIF(provenance->>'collection_id', '') AS collection_id,
                   COALESCE((provenance->>'stored')::boolean, false) AS stored,
                   (provenance->>'bytes')::bigint AS bytes,
                   provenance->>'ext' AS ext, provenance->>'mime' AS mime,
                   provenance->>'description' AS description,
                   COALESCE(provenance->'chats', '[]'::jsonb) AS chats,
                   provenance->>'doc_hash' AS doc_hash,
                   provenance->>'plan_id' AS plan_id,
                   provenance->>'previous_version_id' AS previous_version_id,
                   provenance->>'superseded_by' AS superseded_by,
                   provenance->>'proposed_for' AS proposed_for,
                   provenance->>'plan_author' AS plan_author,
                   provenance->>'version_note' AS version_note,
                   provenance->>'approach' AS approach,
                   provenance->>'risks' AS risks,
                   provenance->>'success_criteria' AS success_criteria,
                   provenance->>'step_seq' AS step_seq,
                   provenance->'run_log' AS run_log,
                   created_at AS created_at_ts,
""" + _TEAM_COLS

# a plan version that is the plan itself: not replaced by a newer version, not a proposed edit
_LATEST_ONLY = (
    " AND COALESCE(provenance->>'superseded_by', '') = ''"
    " AND COALESCE(provenance->>'proposed_for', '') = ''"
)
_LATEST_ONLY_D = _LATEST_ONLY.replace("provenance", "d.provenance")


def _bumps_document_catalog(method):
    """After a store method that adds, removes, moves, reviews or keeps a user's documents
    (first argument ``user_id``), retire that user's cached per-turn document catalog (see
    ``document_catalog``). Best effort: a failure only leaves the short TTL to do it."""

    @functools.wraps(method)
    async def wrapper(self, user_id, *args, **kwargs):
        result = await method(self, user_id, *args, **kwargs)
        await asyncio.to_thread(_document_catalog.invalidate_catalog, user_id)
        return result

    return wrapper


def _bumps_document_catalog_of_chat(method):
    """Same, for the methods that delete by chat id and return ``[{user_id, ...}]``."""

    @functools.wraps(method)
    async def wrapper(self, chat_id, *args, **kwargs):
        result = await method(self, chat_id, *args, **kwargs)
        for uid in {r.get("user_id") for r in result or [] if isinstance(r, dict)}:
            await asyncio.to_thread(_document_catalog.invalidate_catalog, uid)
        return result

    return wrapper

# chunk (unaliased outer ``kg_nodes``) belongs to one of the caller's documents that matches
_DOC_IN_COLLECTION = """
                  AND EXISTS (
                      SELECT 1 FROM kg_nodes d
                      WHERE d.node_type = 'document'
                        AND d.id = CAST(kg_nodes.provenance->>'doc_id' AS uuid)
                        AND __VISIBLE__
                        AND {cond})""".replace("__VISIBLE__", _doc_visible("d."))


def _doc_fts_floor_factor() -> float:
    """Share of the similarity floor a full-text-only document hit must reach
    (``SPARKY_DOCUMENT_FTS_FLOOR_FACTOR``, default 0.5)."""
    try:
        return max(0.0, float((os.getenv("SPARKY_DOCUMENT_FTS_FLOOR_FACTOR") or "").strip() or 0.5))
    except ValueError:
        return 0.5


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
    out = {
        "origin": ORIGIN_CONVERSATION,
        "speaker": new.get("speaker") or "user",
        "uncited": True,
    }
    if new.get(SAID_BY_KEY):
        out[SAID_BY_KEY] = str(new[SAID_BY_KEY])  # a delegate's claim keeps its attribution
    return out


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
    if not new or new in existing or not adds_information(existing, new):
        return existing
    if not existing:
        return new[:SUMMARY_CAP]
    return (existing + "\n" + new)[:SUMMARY_CAP]


def _check_scope(
    namespace: str, user_id: Optional[str], private: bool = False
) -> None:
    """Domain nodes are global (no user); persona and self nodes need an owner.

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
        if not user_id:
            raise ValueError("self namespace requires a user_id")
    else:
        raise ValueError(f"unknown namespace: {namespace!r}")


class CollectionNameTaken(ValueError):
    """The user already has a document collection with this name."""


class KGStore(TeamNotesMixin, ChatPassagesMixin):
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
        PRIVATE domain nodes (``private=True``), one per user for the self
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
            scope = f"{namespace}:{user_id}"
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
            if namespace in ("persona", "self") or private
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
        if namespace in ("persona", "self") or private:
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
              AND team_id IS NULL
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

    async def find_exact_private_label(
        self,
        user_id: str,
        label: str,
        *,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's private domain nodes (mergeable types) with the same
        normalised label (casefold, whitespace collapsed), oldest first."""
        _check_scope("domain", user_id, True)
        wanted = normalize_label(label)
        if not wanted:
            return []
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance, created_at
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = ANY(:node_types)
              AND lower(regexp_replace(btrim(label), '\\s+', ' ', 'g')) = :lowered
            ORDER BY created_at, id
            """
        )
        params = {
            "user_id": user_id,
            "node_types": list(_MERGEABLE_TYPES),
            "lowered": wanted.lower(),
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows if normalize_label(r["label"]) == wanted]

    async def find_mentioned_private_labels(
        self,
        user_id: str,
        content: str,
        *,
        limit: int = 20,
        session: Any = None,
    ) -> List[str]:
        """Labels of this user's private domain concept/fact nodes that occur
        (case-insensitively, at least 4 characters) in ``content``; longest label
        first, then most recently updated."""
        _check_scope("domain", user_id, True)
        lowered = (content or "").lower()
        if not lowered.strip():
            return []
        sql = text(
            """
            SELECT label
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id
              AND node_type = ANY(:node_types)
              AND length(btrim(label)) >= 4
              AND position(lower(btrim(label)) in :lowered) > 0
            ORDER BY length(btrim(label)) DESC, updated_at DESC
            LIMIT :limit
            """
        )
        params = {
            "user_id": user_id,
            "node_types": ["concept", "fact"],
            "lowered": lowered,
            "limit": limit,
        }
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [r["label"] for r in rows]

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
        merge_into: Optional[uuid.UUID] = None,
        unretire: bool = False,
        same_chat: bool = False,
        session: Any = None,
    ) -> Tuple[uuid.UUID, bool]:
        """Insert a node, or merge into a near-duplicate. Returns (id, created).

        A RETIRED self node (``provenance['self'].retired``) is left exactly as it is
        unless ``unretire`` is set (a deliberate ``reflect`` in a clean chat) or the
        sighting is a user's explicit statement: it then becomes live again with the
        new wording and ``retired`` moves to ``retired_history``.

        ``same_chat`` (self scope, with ``merge_into``) marks a merge into a view
        recorded from this very chat (``find_self_same_chat``): the sighting is
        merged like any other (evidence is per thread, so a second sighting from
        one chat adds none), but the wording is only replaced by the assistant's own
        reflection over text it did not write itself; never concatenated.

        ``merge_into`` is a node of the SAME scope the caller (the compiler's
        same-claim judge) decided is the same claim: the new sighting merges
        into it whatever the similarity (the better label and summary are kept).
        It is ignored when that node is not in this scope any more.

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
            same_claim = False
            if merge_into is not None:
                matches = await self._scoped_node(
                    namespace, merge_into, user_id, private, session=s
                )
                same_claim = bool(matches)
            if namespace == "persona" and not matches:
                matches = await self.find_exact_label(
                    user_id,
                    node_type,
                    label,
                    subject_key_of(provenance),
                    session=s,
                )
            if namespace == "domain" and private and not matches:
                # Persona already merges on an identical label. A private note
                # re-emitted under the exact label of an existing one (the
                # compiler hints known labels) must merge even when its new
                # summary embeds too far away for the similarity fallback.
                matches = await self.find_exact_private_label(
                    user_id, label, session=s
                )
            if namespace == "self" and not matches:
                matches = await self._find_self_label(
                    user_id, node_type, label, session=s
                )
            if namespace == "self" and (
                not matches or is_retired(matches[0].get("provenance"))
            ):
                # The same view in other words: one node per user and kind, however
                # it is phrased (see ``find_self_near_duplicate``). A live near-
                # duplicate wins over a retired same-label match.
                near = await self.find_self_near_duplicate(
                    user_id, node_type, label, summary, embedding, session=s
                )
                if near and (not matches or not is_retired(near[0].get("provenance"))):
                    matches = near
            if not matches and namespace != "self":
                # Persona nodes only ever merge with the same type: a
                # "goal" must never swallow a "fact".
                matches = await self.find_similar(
                    namespace,
                    embedding,
                    user_id=user_id,
                    threshold=threshold,
                    limit=1,
                    node_types=(
                        [node_type] if namespace == "persona" else _MERGEABLE_TYPES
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
                    # Latest wording wins for reflections only (one previous wording
                    # is kept in the provenance), and never over text a user stated
                    # explicitly; an inferred sighting cannot rewrite a lesson.
                    old_prov = match.get("provenance") or {}
                    revive = False
                    if is_retired(old_prov):
                        new_contribs = (provenance.get("self") or {}).get("contribs") or []
                        revive = bool(unretire) or any(
                            isinstance(c, dict) and c.get("explicit") for c in new_contribs
                        )
                        if not revive:
                            return match["id"], False
                    replaced = bool(
                        (label or "").strip()
                        and (summary or "").strip()
                        and text_may_be_replaced(
                            old_prov.get("self"), provenance.get("self"), node_type
                        )
                    )
                    if replaced and same_chat:
                        # One chat, one thought: the first wording stays unless the
                        # assistant's own reflection comes over noticed text.
                        # (the compiler also marks assistant-quoted views as reflected;
                        # what tells the tool's own write apart is its source tag)
                        # Text first seen only in chats with outside content is never
                        # entitled: a clean sighting replaces it (as the ordinary merge
                        # does), or it would go live with that wording.
                        replaced = bool(
                            not text_is_entitled(old_prov.get("self"))
                            or (
                                provenance.get("source") == "reflect"
                                and not any(
                                    isinstance(x, dict) and x.get("source") == "reflect"
                                    for x in old_prov.get("sources") or []
                                )
                            )
                        )
                    previous = None
                    if replaced and (
                        (match.get("label") or "") != (label or "")
                        or (match.get("summary") or "") != (summary or "").strip()
                    ):
                        previous = {
                            "label": match.get("label") or "",
                            "summary": match.get("summary") or "",
                        }
                    merged_summary = (
                        (summary or "").strip()[:SUMMARY_CAP]
                        if replaced
                        else match.get("summary") or ""
                    )
                    merged_prov = {
                        **{k: v for k, v in old_prov.items() if k != "self"},
                        "self": merge_self_provenance(
                            old_prov.get("self"),
                            provenance.get("self"),
                            replace_text=replaced,
                            previous=previous,
                            unretire=revive,
                        ),
                    }
                    if replaced:
                        entry = _source_entry(provenance)
                        sources = [dict(x) for x in (old_prov.get("sources") or [])]
                        if not sources or sources[-1] != entry:
                            sources.append(entry)
                        merged_prov["sources"] = sources[-SOURCES_CAP:]
                else:
                    explicit_replace = bool(
                        replace_summary and (summary or "").strip()
                    )
                    if explicit_replace:
                        merged_summary = (summary or "").strip()[:SUMMARY_CAP]
                    elif same_claim:
                        # One claim, two wordings: keep the fuller statement
                        # instead of gluing both together.
                        old_s = (match.get("summary") or "").strip()
                        new_s = (summary or "").strip()
                        merged_summary = (
                            new_s[:SUMMARY_CAP]
                            if len(new_s) > len(old_s) * 1.2
                            else old_s or new_s[:SUMMARY_CAP]
                        )
                    else:
                        merged_summary = _merge_summary(match.get("summary"), summary)
                    merged_prov = merge_node_provenance(
                        match.get("provenance"), provenance
                    )
                    replaced = bool(
                        replace_summary
                        and (summary or "").strip()
                        and (label or "").strip()
                    )
                    if same_claim and not replaced:
                        kept = _claims.better_label(match.get("label"), label)
                        if kept and kept != (match.get("label") or ""):
                            label, replaced = kept, True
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

    async def _scoped_node(
        self,
        namespace: str,
        node_id: uuid.UUID,
        user_id: Optional[str],
        private: bool,
        *,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The node ``node_id`` as a one-element list when it lives in exactly this
        scope (shared domain, a user's private domain, a user's persona, self)."""
        scope = (
            "user_id = :user_id"
            if namespace in ("persona", "self") or private
            else "user_id IS NULL"
        )
        params: Dict[str, Any] = {"id": node_id, "namespace": namespace}
        if namespace in ("persona", "self") or private:
            params["user_id"] = user_id
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id, node_type, label, summary, provenance FROM kg_nodes "
                        "WHERE id = :id AND namespace = CAST(:namespace AS kg_namespace) "
                        f"AND node_type <> 'user' AND {scope}"
                    ),
                    params,
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    # -- entities (the things notes are about) ---------------------------------

    @staticmethod
    def _entity_scope(user_id: Optional[str], private: bool) -> str:
        if private:
            return "user_id = :user_id AND provenance->>'origin' = 'conversation'"
        return "user_id IS NULL"

    async def find_entities(
        self,
        keys: Sequence[str],
        *,
        user_id: Optional[str] = None,
        private: bool = False,
        first_names: bool = False,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Entities of one scope (shared, or a user's private ones) whose key or
        any alias key is in ``keys``, oldest first. ``first_names`` also matches a
        person by the first word of their name (for finding who a message names;
        never used to decide that two entities are the same)."""
        keys = sorted({k for k in keys or [] if k})
        if not keys:
            return []
        _check_scope("domain", user_id, private)
        params: Dict[str, Any] = {"keys": keys}
        if private:
            params["user_id"] = user_id
        first_sql = (
            "OR (provenance->'entity'->>'kind' = 'person' AND "
            "split_part(provenance->'entity'->>'key', ' ', 1) = ANY(:keys))"
            if first_names
            else ""
        )
        sql = text(
            f"""
            SELECT id, label, summary, provenance, created_at
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND node_type = '{ENTITY_NODE_TYPE}'
              AND {self._entity_scope(user_id, private)}
              AND (provenance->'entity'->>'key' = ANY(:keys)
                   OR EXISTS (
                       SELECT 1 FROM jsonb_array_elements_text(
                           COALESCE(provenance->'entity'->'alias_keys', '[]'::jsonb)) a
                       WHERE a = ANY(:keys))
                   {first_sql})
            ORDER BY created_at, id
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def list_entities(
        self,
        *,
        user_id: Optional[str] = None,
        private: bool = False,
        kind: Optional[str] = None,
        limit: int = 1000,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Entities of one scope (optionally of one kind), oldest first."""
        _check_scope("domain", user_id, private)
        params: Dict[str, Any] = {"limit": limit}
        if private:
            params["user_id"] = user_id
        kind_sql = ""
        if kind:
            kind_sql = "AND provenance->'entity'->>'kind' = :kind"
            params["kind"] = kind
        sql = text(
            f"""
            SELECT id, label, summary, provenance, created_at
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND node_type = '{ENTITY_NODE_TYPE}'
              AND {self._entity_scope(user_id, private)} {kind_sql}
            ORDER BY created_at, id LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def update_entity(
        self,
        entity_id: uuid.UUID,
        *,
        provenance: Dict[str, Any],
        label: Optional[str] = None,
        embedding: Optional[Sequence[float]] = None,
        session: Any = None,
    ) -> None:
        sets = ["provenance = CAST(:prov AS jsonb)", "updated_at = now()"]
        params: Dict[str, Any] = {"prov": json.dumps(provenance), "id": entity_id}
        if label is not None:
            sets.append("label = :label")
            params["label"] = label
        if embedding is not None:
            sets.append("embedding = CAST(:emb AS vector)")
            params["emb"] = vector_literal(embedding)
        async with self.session(session) as s:
            await s.execute(
                text(
                    f"UPDATE kg_nodes SET {', '.join(sets)} WHERE id = :id "
                    f"AND node_type = '{ENTITY_NODE_TYPE}'"
                ),
                params,
            )

    async def merge_entities(
        self,
        keep: Dict[str, Any],
        dups: List[Dict[str, Any]],
        *,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Merge duplicate entities (rows from ``find_entities``) into ``keep``:
        edges are re-pointed (a twin edge sums its evidence), provenance sources
        and URLs unioned, aliases and alias keys unioned (each duplicate's own
        name becomes an alias), the duplicates deleted. Returns the kept entity's
        merged provenance (already written)."""
        async with self.session(session) as s:
            await self._merge_group(s, keep, dups)
            prov = (
                await s.execute(
                    text("SELECT provenance FROM kg_nodes WHERE id = :id"),
                    {"id": keep["id"]},
                )
            ).scalar()
            prov = dict(prov or {})
            ent = dict(prov.get("entity") or {})
            aliases = list(ent.get("aliases") or [])
            keys = list(ent.get("alias_keys") or [])
            names = [(d.get("label") or "", (d.get("provenance") or {}).get("entity") or {})
                     for d in dups]
            asrc = dict(ent.get("alias_sources") or {})
            for (label, dent), d in zip(names, dups):
                threads = [
                    str(x["thread_id"])
                    for x in ((d.get("provenance") or {}).get("sources") or [])
                    if isinstance(x, dict) and x.get("thread_id")
                ]
                for name in [label, *(dent.get("aliases") or [])]:
                    from knowledge_graph.schema import entity_key

                    k = entity_key(name)
                    if k and k != ent.get("key") and k not in keys:
                        keys.append(k)
                        aliases.append(name)
                        if threads:
                            asrc[k] = threads[-20:]
            ent["aliases"] = aliases[:10]
            ent["alias_keys"] = keys[:10]
            ent["alias_sources"] = {k: v for k, v in asrc.items() if k in keys[:10]}
            prov["entity"] = ent
            await s.execute(
                text(
                    "UPDATE kg_nodes SET provenance = CAST(:prov AS jsonb), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"prov": json.dumps(prov), "id": keep["id"]},
            )
        return prov

    async def link_about(
        self,
        note_id: uuid.UUID,
        entity_id: uuid.UUID,
        provenance: Dict[str, Any],
        *,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Link a note to the entity it is about (reinforces on repeat). The edge
        is always stored on the domain namespace, whatever the note's."""
        return await self.upsert_edge(
            note_id, entity_id, "domain", ABOUT_RELATION, provenance, session=session
        )

    async def entity_notes(
        self,
        entity_ids: Sequence[uuid.UUID],
        *,
        user_id: Optional[str] = None,
        per_entity: int = 4,
        eligible_only: bool = False,
        include_owner_persona: bool = False,
        session: Any = None,
    ) -> Dict[uuid.UUID, List[Dict[str, Any]]]:
        """The strongest notes about each entity, by edge relevance, for PROMPTS
        and tools: cited shared notes, the caller's private domain notes and the
        caller's notes about OTHER people. The owner's own persona notes only with
        ``include_owner_persona`` (tools and the brain map; prompts leave them to
        the persona gate) and then only those that pass that gate (the user's anchor
        links them with at least ``persona_min_evidence()``). Never another user's
        notes, or private notes
        of a tainted thread or with instruction-shaped text. With
        ``eligible_only`` (prompts) a note about ANOTHER person must also pass the
        persona evidence gate like owner items: at least
        ``persona_min_evidence()`` sightings, or one saved with ``remember``. Rows carry the note
        (id, namespace, node_type, label, summary, provenance, user_id), the
        edge ``relevance`` and the ``entity_id``."""
        ids = [i for i in entity_ids or []]
        if not ids:
            return {}
        params: Dict[str, Any] = {"ids": ids}
        if user_id:
            note_scope = (
                "((n.namespace = CAST('domain' AS kg_namespace) "
                "AND (n.user_id IS NULL OR n.user_id = :user_id)) "
                "OR (n.namespace = CAST('persona' AS kg_namespace) "
                "AND n.user_id = :user_id "
                "AND COALESCE(n.provenance->'subject'->>'key', '') <> ''))"
            )
            ent_scope = "(t.user_id IS NULL OR t.user_id = :user_id)"
            params["user_id"] = user_id
            if include_owner_persona:
                note_scope = (
                    f"({note_scope} OR (n.namespace = CAST('persona' AS kg_namespace) "
                    "AND n.user_id = :user_id "
                    "AND COALESCE(n.provenance->'subject'->>'key', '') = '' "
                    "AND EXISTS (SELECT 1 FROM kg_edges pe "
                    "JOIN kg_nodes pa ON pa.id = pe.source_id "
                    "AND pa.namespace = CAST('persona' AS kg_namespace) "
                    "AND pa.node_type = 'user' AND pa.user_id = :user_id "
                    "WHERE pe.target_id = n.id "
                    "AND pe.namespace = CAST('persona' AS kg_namespace) "
                    "AND (pe.evidence_count >= :min_evidence "
                    "OR COALESCE(n.provenance->'sources', '[]'::jsonb) "
                    "@> CAST('[{\"source\": \"remember\"}]' AS jsonb)))))"
                )
                params["min_evidence"] = persona_min_evidence()
        else:
            note_scope = (
                "(n.namespace = CAST('domain' AS kg_namespace) AND n.user_id IS NULL)"
            )
            ent_scope = "t.user_id IS NULL"
        sql = text(
            f"""
            SELECT e.target_id AS entity_id, n.id, CAST(n.namespace AS text) AS namespace,
                   n.node_type, n.label, n.summary, n.provenance, n.user_id,
                   e.evidence_count, e.last_reinforced_at,
                   {_relevance.relevance_sql("e", "n", "t")} AS relevance
            FROM kg_edges e
            JOIN kg_nodes n ON n.id = e.source_id
            JOIN kg_nodes t ON t.id = e.target_id
            WHERE e.relation = '{ABOUT_RELATION}' AND e.target_id = ANY(:ids)
              AND n.node_type NOT IN ('{ENTITY_NODE_TYPE}', 'user', 'episode', 'proposal',
                                      'document', 'doc_chunk', 'chat_chunk')
              AND {note_scope} AND {ent_scope}
            ORDER BY relevance DESC, e.last_reinforced_at DESC, n.id
            """
        )
        async with self.session(session) as s:
            rows = [dict(r) for r in (await s.execute(sql, params)).mappings().all()]
            private = [r for r in rows if r.get("user_id")]
            blocked: set = set()
            if private:
                threads = [
                    str(x["thread_id"])
                    for r in private
                    for x in ((r.get("provenance") or {}).get("sources") or [])
                    if isinstance(x, dict) and x.get("thread_id")
                ]
                try:
                    blocked = await self._tainted_threads_among(threads, session=s)
                except Exception:
                    logger.warning("Taint check failed; hiding private notes", exc_info=True)
                    blocked = None  # type: ignore[assignment]
        out: Dict[uuid.UUID, List[Dict[str, Any]]] = {}
        for r in rows:
            if r.get("user_id"):
                if blocked is None:
                    continue
                if not conversation_text_is_safe(r.get("label"), r.get("summary")):
                    continue
                if any(
                    str(x.get("thread_id")) in blocked
                    for x in ((r.get("provenance") or {}).get("sources") or [])
                    if isinstance(x, dict)
                ):
                    continue
            if eligible_only and r["namespace"] == "persona":
                srcs = [
                    x
                    for x in ((r.get("provenance") or {}).get("sources") or [])
                    if isinstance(x, dict)
                ]
                if len(srcs) < persona_min_evidence() and not any(
                    x.get("source") == "remember" for x in srcs
                ):
                    continue
            bucket = out.setdefault(r["entity_id"], [])
            if len(bucket) < per_entity:
                bucket.append(r)
        return out

    async def prune_orphan_entities(
        self, user_id: str, *, session: Any = None
    ) -> int:
        """Delete the user's private entities that no note is about any more."""
        if not user_id:
            return 0
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    f"""
                    DELETE FROM kg_nodes n
                    WHERE n.namespace = CAST('domain' AS kg_namespace)
                      AND n.node_type = '{ENTITY_NODE_TYPE}'
                      AND n.user_id = :user_id
                      AND NOT EXISTS (
                          SELECT 1 FROM kg_edges e WHERE e.target_id = n.id)
                    """
                ),
                {"user_id": user_id},
            )
        return int(res.rowcount or 0)

    async def find_same_claim_candidates(
        self,
        namespace: str,
        embedding: Sequence[float],
        *,
        user_id: Optional[str] = None,
        private: bool = False,
        node_type: str,
        subject_key: str = "",
        entity_ids: Sequence[uuid.UUID] = (),
        threshold: float = 0.72,
        limit: int = 4,
        exclude_ids: Sequence[uuid.UUID] = (),
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Existing notes that MAY state the same claim as a new one: same scope,
        compatible type (``claims.type_family``), cosine >= ``threshold`` and
        either the same subject (persona) or a shared entity (domain). The
        caller's judge decides; this only narrows the field."""
        _check_scope(namespace, user_id, private)
        if namespace not in ("domain", "persona"):
            return []
        types = list(_claims.type_family(namespace, node_type))
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding),
            "namespace": namespace,
            "types": types,
            "threshold": threshold,
            "limit": limit,
            "exclude": [str(i) for i in exclude_ids],
        }
        if namespace == "persona":
            scope = "n.user_id = :user_id"
            params["user_id"] = user_id
            params["subject_key"] = subject_key or ""
            link = "AND COALESCE(n.provenance->'subject'->>'key', '') = :subject_key"
            if subject_key and entity_ids:
                # Two notes about the same PERSON entity are about the same
                # subject even when spelled "Priya" and "Priya Raman"; a note
                # about somebody else never joins an owner note (empty key).
                params["eids"] = [str(i) for i in entity_ids]
                link = (
                    "AND (COALESCE(n.provenance->'subject'->>'key', '') = :subject_key "
                    "OR (COALESCE(n.provenance->'subject'->>'key', '') <> '' "
                    "AND EXISTS (SELECT 1 FROM kg_edges e WHERE e.source_id = n.id "
                    f"AND e.relation = '{ABOUT_RELATION}' "
                    "AND e.target_id = ANY(CAST(:eids AS uuid[])))))"
                )
        else:
            if private:
                scope = "n.user_id = :user_id AND n.provenance->>'origin' = 'conversation'"
                params["user_id"] = user_id
            else:
                scope = "n.user_id IS NULL"
            if not entity_ids:
                return []  # without a shared entity the plain similarity rule applies
            params["eids"] = [str(i) for i in entity_ids]
            link = (
                "AND EXISTS (SELECT 1 FROM kg_edges e WHERE e.source_id = n.id "
                f"AND e.relation = '{ABOUT_RELATION}' "
                "AND e.target_id = ANY(CAST(:eids AS uuid[])))"
            )
        sql = text(
            f"""
            SELECT n.id, n.node_type, n.label, n.summary, n.provenance, n.created_at,
                   1 - (n.embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes n
            WHERE n.namespace = CAST(:namespace AS kg_namespace)
              AND n.embedding IS NOT NULL AND {scope}
              AND n.team_id IS NULL
              AND n.node_type = ANY(:types)
              AND NOT (n.id::text = ANY(:exclude))
              {link}
              AND 1 - (n.embedding <=> CAST(:embedding AS vector)) >= :threshold
            ORDER BY similarity DESC, n.created_at
            LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def find_thread_remembered(
        self,
        user_id: str,
        thread_id: str,
        embedding: Sequence[float],
        *,
        threshold: float = 0.72,
        limit: int = 3,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's notes (persona or private domain) that the ``remember`` tool
        saved in THIS chat and that are close in meaning to ``embedding``: the
        compiler must not store a second copy of them."""
        sql = text(
            """
            SELECT n.id, CAST(n.namespace AS text) AS namespace, n.node_type, n.label,
                   n.summary, n.provenance,
                   1 - (n.embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes n
            WHERE n.user_id = :user_id AND n.embedding IS NOT NULL
              AND n.node_type NOT IN ('user', 'episode', 'entity')
              AND jsonb_typeof(n.provenance->'sources') = 'array'
              AND EXISTS (
                  SELECT 1 FROM jsonb_array_elements(n.provenance->'sources') s
                  WHERE s->>'source' = 'remember' AND s->>'thread_id' = :thread_id)
              AND 1 - (n.embedding <=> CAST(:embedding AS vector)) >= :threshold
            ORDER BY similarity DESC LIMIT :limit
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql,
                    {
                        "user_id": user_id,
                        "thread_id": thread_id,
                        "embedding": vector_literal(embedding),
                        "threshold": threshold,
                        "limit": limit,
                    },
                )
            ).mappings().all()
        return [dict(r) for r in rows]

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

    async def chat_speaker(self, thread_id: str, *, session: Any = None) -> Optional[str]:
        """Who is talking in the chat when it is not the account owner: the
        ``speaker`` property of the chat node, else the name of its delegate (see
        ``chat_delegate``; ``DELEGATE_GENERIC_NAME`` when it gave no safe name), else
        None. Worker task threads follow their chat. Errors propagate."""
        chat_id = str(thread_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT CAST(properties AS jsonb)->>'speaker', "
                        "CAST(properties AS jsonb)->'delegate' "
                        "FROM nodes WHERE id = :id"
                    ),
                    {"id": f"chat:{chat_id}"},
                )
            ).first()
        from knowledge_graph.schema import (
            DELEGATE_GENERIC_NAME,
            clean_chat_speaker,
            clean_delegate_name,
        )

        if row is None:
            return None
        speaker = clean_chat_speaker(row[0])
        if speaker:
            return speaker
        delegate = _json_object(row[1])
        if delegate is None:
            return None
        return clean_delegate_name(delegate.get("name")) or DELEGATE_GENERIC_NAME

    async def chat_delegate(
        self, thread_id: str, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """``{"name": str | None}`` when the chat is a delegate chat (someone typing
        from the owner's account said they act for the owner), else None. The flag is
        sticky: nothing clears it. Worker task threads follow their chat. Errors
        propagate."""
        chat_id = str(thread_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT CAST(properties AS jsonb)->'delegate' "
                        "FROM nodes WHERE id = :id"
                    ),
                    {"id": f"chat:{chat_id}"},
                )
            ).first()
        delegate = _json_object(row[0]) if row is not None else None
        if delegate is None:
            return None
        from knowledge_graph.schema import clean_delegate_name

        return {"name": clean_delegate_name(delegate.get("name"))}

    async def mark_chat_delegate(
        self,
        thread_id: str,
        name: Optional[str] = None,
        *,
        via: str = "opening",
        session: Any = None,
    ) -> bool:
        """Flag the chat as a delegate chat (name validated, or dropped). Sticky:
        an existing flag is never replaced or cleared; a name is only filled in when
        the flag has none. Returns whether the chat exists. Errors propagate."""
        from knowledge_graph.schema import clean_delegate_name

        chat_id = str(thread_id).split(":task:", 1)[0]
        clean = clean_delegate_name(name)
        flag = {"delegate": {"name": clean, "via": via if via in ("opening", "model", "cli") else "model"}}
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    "UPDATE nodes SET properties = CAST("
                    "CAST(:flag AS jsonb) || "
                    "COALESCE(CAST(properties AS jsonb), CAST('{}' AS jsonb)) AS json) "
                    "WHERE id = :id AND "
                    "CAST(properties AS jsonb)->'delegate' IS NULL"
                ),
                {"flag": json.dumps(flag), "id": f"chat:{chat_id}"},
            )
            if clean and not res.rowcount:
                await s.execute(
                    text(
                        "UPDATE nodes SET properties = CAST(jsonb_set("
                        "CAST(properties AS jsonb), CAST('{delegate,name}' AS text[]), "
                        "to_jsonb(CAST(:name AS text))) AS json) "
                        "WHERE id = :id AND "
                        "CAST(properties AS jsonb)->'delegate' IS NOT NULL AND "
                        "(CAST(properties AS jsonb)#>>'{delegate,name}') IS NULL"
                    ),
                    {"name": clean, "id": f"chat:{chat_id}"},
                )
            exists = (
                await s.execute(
                    text("SELECT 1 FROM nodes WHERE id = :id"), {"id": f"chat:{chat_id}"}
                )
            ).first()
        return exists is not None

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
            SELECT id, namespace, node_type, label, summary, provenance, user_id, team_id,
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
            WHERE embedding IS NULL AND node_type <> 'user' AND team_id IS NULL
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
            "WHERE embedding IS NULL AND node_type <> 'user' AND team_id IS NULL"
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

    async def cleanup_notes(
        self, user_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """The user's notes for the duplicate cleanup, oldest first: persona items
        (owner and third-party, never the anchor or episodes) and private
        conversation-derived domain notes, with their embedding."""
        sql = text(
            """
            SELECT id, CAST(namespace AS text) AS namespace, node_type, label, summary,
                   provenance, created_at, CAST(embedding AS text) AS emb
            FROM kg_nodes
            WHERE user_id = :user_id AND embedding IS NOT NULL
              AND ((namespace = CAST('persona' AS kg_namespace)
                    AND node_type = ANY(:ptypes))
                   OR (namespace = CAST('domain' AS kg_namespace)
                       AND node_type = ANY(:dtypes)
                       AND provenance->>'origin' = 'conversation'))
            ORDER BY created_at, id
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql,
                    {
                        "user_id": user_id,
                        "ptypes": list(PERSONA_NODE_TYPES),
                        "dtypes": ["concept", "fact"],
                    },
                )
            ).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["embedding"] = [float(x) for x in d.pop("emb").strip("[]").split(",")]
            except (ValueError, AttributeError):
                continue
            out.append(d)
        return out

    async def notes_for_entity_backfill(
        self, user_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """The user's notes not yet scanned for entities (``provenance.entity_scan``
        unset): persona items and private conversation-derived domain notes."""
        sql = text(
            """
            SELECT id, CAST(namespace AS text) AS namespace, node_type, label, summary,
                   provenance, created_at
            FROM kg_nodes
            WHERE user_id = :user_id
              AND COALESCE(provenance->>'entity_scan', '') = ''
              AND ((namespace = CAST('persona' AS kg_namespace)
                    AND node_type = ANY(:ptypes))
                   OR (namespace = CAST('domain' AS kg_namespace)
                       AND node_type = ANY(:dtypes)
                       AND provenance->>'origin' = 'conversation'))
            ORDER BY created_at, id
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql,
                    {
                        "user_id": user_id,
                        "ptypes": list(PERSONA_NODE_TYPES),
                        "dtypes": ["concept", "fact"],
                    },
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def mark_entity_scanned(
        self, note_id: uuid.UUID, version: str = "v1", *, session: Any = None
    ) -> None:
        async with self.session(session) as s:
            await s.execute(
                text(
                    "UPDATE kg_nodes SET provenance = jsonb_set(provenance, "
                    "'{entity_scan}', to_jsonb(CAST(:v AS text))) WHERE id = :id"
                ),
                {"v": version, "id": note_id},
            )

    async def has_about_edge(
        self, note_id: uuid.UUID, entity_id: uuid.UUID, *, session: Any = None
    ) -> bool:
        async with self.session(session) as s:
            return bool(
                (
                    await s.execute(
                        text(
                            "SELECT 1 FROM kg_edges WHERE source_id = :n "
                            f"AND target_id = :e AND relation = '{ABOUT_RELATION}'"
                        ),
                        {"n": note_id, "e": entity_id},
                    )
                ).first()
            )

    async def merge_claim_pair(
        self,
        keep: Dict[str, Any],
        dup: Dict[str, Any],
        *,
        session: Any = None,
    ) -> None:
        """Merge ``dup`` into the older ``keep`` (same claim): edges re-pointed,
        provenance sources unioned, the better label and the fuller summary kept,
        and a persona node left with ONE anchor edge (of its own type)."""
        async with self.session(session) as s:
            fresh = {
                r["id"]: dict(r)
                for r in (
                    await s.execute(
                        text(
                            "SELECT id, CAST(namespace AS text) AS namespace, node_type, "
                            "label, summary, provenance FROM kg_nodes "
                            "WHERE id = ANY(:ids) AND team_id IS NULL"
                        ),
                        {"ids": [keep["id"], dup["id"]]},
                    )
                ).mappings().all()
            }
            if keep["id"] not in fresh or dup["id"] not in fresh:
                return
            keep, dup = fresh[keep["id"]], fresh[dup["id"]]
            await self._merge_group(s, keep, [dup])
            old_s = (keep.get("summary") or "").strip()
            new_s = (dup.get("summary") or "").strip()
            summary = new_s if len(new_s) > len(old_s) * 1.2 else old_s or new_s
            label = _claims.better_label(keep.get("label"), dup.get("label"))
            await s.execute(
                text(
                    "UPDATE kg_nodes SET summary = :summary, label = :label, "
                    "updated_at = now() WHERE id = :id"
                ),
                {"summary": summary[:SUMMARY_CAP], "label": label, "id": keep["id"]},
            )
            if keep.get("namespace") == "persona":
                await self._normalize_anchor_edges(s, keep["id"], keep["node_type"])

    @staticmethod
    async def _normalize_anchor_edges(
        session: Any, node_id: uuid.UUID, node_type: str
    ) -> None:
        """Leave one anchor -> node edge (relation of the node's own type), with
        the evidence of all of them summed (weight capped)."""
        relation = _kg_types.persona_default_relations().get(node_type)
        rows = (
            await session.execute(
                text(
                    "SELECT e.id, e.relation, e.evidence_count, e.last_reinforced_at "
                    "FROM kg_edges e JOIN kg_nodes a ON a.id = e.source_id "
                    "WHERE e.target_id = :id AND a.node_type = 'user' "
                    "ORDER BY e.id"
                ),
                {"id": node_id},
            )
        ).mappings().all()
        if len(rows) < 2:
            return
        keep = next((r for r in rows if r["relation"] == relation), rows[0])
        evidence = sum(int(r["evidence_count"] or 0) for r in rows)
        weight = min(EDGE_WEIGHT_MAX, 1.0 + EDGE_WEIGHT_STEP * (evidence - 1))
        latest = max(r["last_reinforced_at"] for r in rows)
        await session.execute(
            text(
                "UPDATE kg_edges SET evidence_count = :ev, weight = :w, "
                "relation = :rel, last_reinforced_at = :lr WHERE id = :id"
            ),
            {"ev": evidence, "w": weight, "rel": relation or keep["relation"],
             "lr": latest, "id": keep["id"]},
        )
        await session.execute(
            text("DELETE FROM kg_edges WHERE id = ANY(:ids)"),
            {"ids": [r["id"] for r in rows if r["id"] != keep["id"]]},
        )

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
        # A team note is never merged into anything, nor anything into it (whatever the
        # caller, judge or maintenance job decided).
        in_team = (
            await session.execute(
                text("SELECT count(*) FROM kg_nodes WHERE id = ANY(:ids) AND team_id IS NOT NULL"),
                {"ids": [anchor["id"]] + [d["id"] for d in dups]},
            )
        ).scalar_one()
        if int(in_team):
            raise ValueError("team notes are never merged")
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
        include_entities: bool = False,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN conversation-derived domain nodes by id, or matching
        ``query`` by meaning or words (no eligibility screen: this is for showing
        and removing what is stored). Never shared nodes or another user's.
        Entities are only found by id (a description never selects one)."""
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
            ent = "" if include_entities else " AND node_type <> 'entity'"
            sql = text(
                f"{select}, {sim} AS similarity, {text_match} AS text_match {base}{ent} "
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
              AND provenance->>'origin' IN ('conversation', 'tool_finding')
            """
        )
        async with self.session(session) as s:
            return int((await s.execute(sql, {"user_id": user_id})).rowcount or 0)

    @_bumps_document_catalog
    async def delete_documents_for_user(
        self, user_id: str, *, session: Any = None
    ) -> int:
        """Delete the uploaded documents and passages of ``user_id`` (user deletion); edges
        cascade. Documents in a TEAM collection (and their passages) are kept: the team owns what
        was shared with it, and the uploader stays recorded (shown as a deleted user once the
        account is gone). Returns the number of nodes removed."""
        if not user_id:
            raise ValueError("delete_documents_for_user requires a user_id")
        sql = text(
            f"""
            DELETE FROM kg_nodes n
            WHERE n.namespace = CAST('domain' AS kg_namespace)
              AND n.user_id = :user_id AND n.node_type IN ('document', 'doc_chunk')
              AND COALESCE(n.provenance->>'collection_id', '') NOT IN ({_ANY_TEAM_COLL})
              AND COALESCE(n.provenance->>'doc_id', '') NOT IN (
                  SELECT CAST(td.id AS text) FROM kg_nodes td
                  WHERE td.user_id = :user_id AND td.node_type = 'document'
                    AND td.provenance->>'collection_id' IN ({_ANY_TEAM_COLL}))
            """
        )
        async with self.session(session) as s:
            return int((await s.execute(sql, {"user_id": user_id})).rowcount or 0)

    async def team_doc_hashes_for_user(self, user_id: str, *, session: Any = None) -> List[str]:
        """Content hashes of ``user_id``'s documents that sit in team collections (their originals
        are kept when the user's files are purged)."""
        if not user_id:
            return []
        sql = text(
            f"""
            SELECT DISTINCT provenance->>'doc_hash' AS h FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace) AND user_id = :user_id
              AND node_type = 'document' AND provenance->>'doc_hash' IS NOT NULL
              AND provenance->>'collection_id' IN ({_ANY_TEAM_COLL})
            """
        )
        async with self.session(session) as s:
            return [r[0] for r in (await s.execute(sql, {"user_id": user_id})).all() if r[0]]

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
            await self._prune_entity_aliases(s, threads)
            return deleted

    @staticmethod
    async def _prune_entity_aliases(session: Any, threads: Sequence[str]) -> None:
        """Drop the aliases of surviving entities whose only sightings came from
        the purged chats (``provenance.entity.alias_sources``: alias key -> the
        chats that showed it; an alias with no recorded source is kept)."""
        rows = (
            await session.execute(
                text(
                    "SELECT id, provenance FROM kg_nodes "
                    "WHERE node_type = 'entity' AND user_id IS NOT NULL "
                    "AND jsonb_typeof(provenance->'entity'->'alias_sources') = 'object'"
                )
            )
        ).mappings().all()
        gone = set(threads)
        for r in rows:
            prov = dict(r["provenance"] or {})
            ent = dict(prov.get("entity") or {})
            asrc = dict(ent.get("alias_sources") or {})
            drop = {
                k for k, v in asrc.items() if v and all(t in gone for t in v)
            }
            if not drop:
                continue
            keys = list(ent.get("alias_keys") or [])
            names = list(ent.get("aliases") or [])
            from knowledge_graph.schema import entity_key as _ek

            ent["aliases"] = [n for n in names if _ek(n) not in drop]
            ent["alias_keys"] = [k for k in keys if k not in drop]
            ent["alias_sources"] = {k: v for k, v in asrc.items() if k not in drop}
            prov["entity"] = ent
            await session.execute(
                text("UPDATE kg_nodes SET provenance = CAST(:p AS jsonb) WHERE id = :id"),
                {"p": json.dumps(prov), "id": r["id"]},
            )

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
                            "AND node_type <> 'entity' "
                            "AND provenance->>'origin' = 'conversation'"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar()
                or 0
            )

    # -- findings (note_finding) -------------------------------------------------

    async def save_finding(
        self,
        user_id: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        provenance: Dict[str, Any],
        *,
        max_findings: int,
        threshold: float = 0.88,
        session: Any = None,
    ) -> Tuple[Optional[uuid.UUID], str]:
        """Store one finding of ``user_id`` (a private ``finding`` node), or refresh
        the user's most similar existing finding (the newer wording and evidence
        replace the old; findings never merge with any other node type).
        Returns ``(id, "created" | "updated")``, or ``(None, "full")`` when the user
        holds ``max_findings`` already and this one is new. Oldest are never deleted."""
        if not user_id:
            raise ValueError("save_finding requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            match = await self.find_similar(
                "domain", embedding, user_id=user_id, threshold=threshold, limit=1,
                node_types=["finding"], private=True, session=s,
            )
            if match:
                node_id = match[0]["id"]
                old = match[0]
                old_prov = old.get("provenance") if isinstance(old.get("provenance"), dict) else {}
                # keep the replaced wording, one level deep (its own `previous` is dropped)
                provenance = {
                    **provenance,
                    "previous": {
                        "label": str(old.get("label") or "")[:120],
                        "summary": str(old.get("summary") or "")[:600],
                        "evidence": str(old_prov.get("evidence") or "")[:300],
                        "chat_id": old_prov.get("chat_id"),
                    },
                }
                await s.execute(
                    text(
                        "UPDATE kg_nodes SET label = :label, summary = :summary, "
                        "embedding = CAST(:embedding AS vector), "
                        "provenance = CAST(:prov AS jsonb), updated_at = now() "
                        "WHERE id = :id AND user_id = :user_id"
                    ),
                    {
                        "label": label, "summary": summary[:SUMMARY_CAP],
                        "embedding": vector_literal(embedding),
                        "prov": json.dumps(provenance), "id": node_id,
                        "user_id": user_id,
                    },
                )
                return node_id, "updated"
            if await self.count_findings(user_id, session=s) >= max_findings:
                return None, "full"
            node_id = await self.insert_node(
                "domain", "finding", label, summary, embedding, provenance,
                user_id=user_id, private=True, session=s,
            )
            return node_id, "created"

    async def count_findings(self, user_id: str, *, session: Any = None) -> int:
        if not user_id:
            return 0
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('domain' AS kg_namespace) "
                            "AND user_id = :user_id AND node_type = 'finding'"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar()
                or 0
            )

    async def search_findings(
        self,
        user_id: str,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.0,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN findings by similarity (never another user's)."""
        if not user_id:
            return []
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance, user_id, updated_at,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND node_type = 'finding' AND user_id = :user_id
              AND embedding IS NOT NULL
              AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity
            ORDER BY similarity DESC
            LIMIT :k
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql,
                    {
                        "embedding": vector_literal(embedding), "user_id": user_id,
                        "min_similarity": min_similarity, "k": max(1, k),
                    },
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def finding_find(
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
        """The caller's own findings by id, or matching ``query`` by meaning or words
        (for ``forget_memory``: no screen, this is for showing and removing)."""
        if not user_id:
            raise ValueError("finding_find requires a user_id")
        params: Dict[str, Any] = {"user_id": user_id, "k": max(1, k)}
        select = "SELECT id, node_type, label, summary, provenance, updated_at"
        base = """
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id AND node_type = 'finding'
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

    async def delete_findings_for_threads(
        self, user_id: str, thread_ids: Sequence[str], *, session: Any = None
    ) -> int:
        """Delete the findings of ``user_id`` saved in these chats (a task thread
        ``<chat>:task:<id>`` counts as its chat)."""
        if not user_id:
            raise ValueError("delete_findings_for_threads requires a user_id")
        chats = sorted({str(t).split(":task:", 1)[0] for t in thread_ids or [] if t})
        if not chats:
            return 0
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id AND node_type = 'finding'
              AND split_part(COALESCE(provenance->>'chat_id', ''), ':task:', 1) = ANY(:chats)
            """
        )
        async with self.session(session) as s:
            return int((await s.execute(sql, {"user_id": user_id, "chats": chats})).rowcount or 0)

    async def delete_findings(
        self, user_id: str, node_ids: Sequence[uuid.UUID], *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Delete these findings of ``user_id``; nothing else qualifies."""
        if not user_id:
            raise ValueError("delete_findings requires a user_id")
        ids = list(node_ids or [])
        if not ids:
            return []
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id AND node_type = 'finding'
              AND id = ANY(:ids)
            RETURNING id, node_type, label, summary, provenance
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"user_id": user_id, "ids": ids})).mappings().all()
        return [dict(r) for r in rows]

    # -- documents (uploaded files; see knowledge_graph/documents.py) --------------

    async def find_document_by_hash(
        self, user_id: str, doc_hash: str, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """The caller's document with this content hash (id, filename, chunks, chars)."""
        if not user_id:
            raise ValueError("find_document_by_hash requires a user_id")
        sql = text(
            """
            SELECT id, label AS filename, provenance,
                   COALESCE((provenance->>'chunks')::int, 0) AS chunks,
                   COALESCE((provenance->>'chars')::int, 0) AS chars
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id AND node_type = 'document'
              AND provenance->>'doc_hash' = :h
            LIMIT 1
            """
        )
        async with self.session(session) as s:
            row = (await s.execute(sql, {"user_id": user_id, "h": doc_hash})).mappings().first()
        return dict(row) if row else None

    @_bumps_document_catalog
    async def save_document(
        self,
        user_id: str,
        doc: Dict[str, Any],
        chunks: Sequence[Dict[str, Any]],
        *,
        max_documents: int,
        session: Any = None,
    ) -> Tuple[Optional[uuid.UUID], str]:
        """Write one document row, its chunk rows and their ``PART_OF`` edges in ONE
        transaction (a failure leaves nothing). ``doc`` has ``filename``, ``summary``,
        ``embedding``, ``provenance``; each chunk ``label``, ``summary``, ``embedding``,
        ``provenance`` (``doc_id`` is added here). Returns ``(id, "created")``,
        ``(None, "full")`` when the user holds ``max_documents`` already (documents and unkept chat
        attachments are counted separately, each against its own maximum), or
        ``(existing id, "exists")`` when the same content hash is already stored (two
        concurrent uploads of one file)."""
        if not user_id:
            raise ValueError("save_document requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            again = await self.find_document_by_hash(
                user_id, doc["provenance"].get("doc_hash", ""), session=s
            )
            if again:
                return again["id"], "exists"
            # Unkept chat attachments have their own cap and are not counted as documents.
            is_chat_upload = (
                doc["provenance"].get("source") == "chat_upload"
                and not doc["provenance"].get("kept")
            )
            count = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM kg_nodes "
                        "WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND user_id = :user_id AND node_type = 'document' "
                        "AND COALESCE(provenance->>'source' = 'chat_upload' "
                        "      AND COALESCE((provenance->>'kept')::boolean, false) = false, false) "
                        "     = :chat_upload"
                    ),
                    {"user_id": user_id, "chat_upload": is_chat_upload},
                )
            ).scalar() or 0
            if int(count) >= max_documents:
                return None, "full"
            doc_id = await self.insert_node(
                "domain", "document", doc["filename"][:200], doc.get("summary") or "",
                doc.get("embedding"), doc["provenance"],
                user_id=user_id, private=True, session=s,
            )
            insert = text(
                """
                INSERT INTO kg_nodes
                    (id, namespace, node_type, label, summary, embedding, provenance, user_id)
                VALUES
                    (:id, CAST('domain' AS kg_namespace), 'doc_chunk', :label, :summary,
                     CAST(:embedding AS vector), CAST(:provenance AS jsonb), :user_id)
                """
            )
            edge = text(
                """
                INSERT INTO kg_edges (source_id, target_id, namespace, relation, provenance)
                VALUES (:source_id, :target_id, CAST('domain' AS kg_namespace), 'PART_OF',
                        CAST(:provenance AS jsonb))
                """
            )
            node_rows: List[Dict[str, Any]] = []
            edge_rows: List[Dict[str, Any]] = []
            for c in chunks:
                cid = uuid.uuid4()
                prov = {**c["provenance"], "doc_id": str(doc_id)}
                node_rows.append(
                    {
                        "id": cid, "label": c["label"][:200],
                        "summary": (c.get("summary") or "")[:SUMMARY_CAP],
                        "embedding": vector_literal(c["embedding"]),
                        "provenance": json.dumps(prov), "user_id": user_id,
                    }
                )
                edge_rows.append(
                    {
                        "source_id": cid, "target_id": doc_id,
                        "provenance": json.dumps({"origin": "document"}),
                    }
                )
            if node_rows:
                await s.execute(insert, node_rows)
                await s.execute(edge, edge_rows)
            return doc_id, "created"

    @_bumps_document_catalog
    async def replace_document_text(
        self,
        user_id: str,
        doc_id: uuid.UUID,
        *,
        doc_update: Dict[str, Any],
        chunks: Sequence[Dict[str, Any]],
        session: Any = None,
    ) -> bool:
        """Rebuild the passages of one of ``user_id``'s own documents in ONE transaction, keeping
        its id (collection, team, uploader and links stay). The old ``doc_chunk`` rows go (their
        edges cascade); ``chunks`` (``label``, ``summary``, ``embedding``, ``provenance``) are
        inserted with their ``PART_OF`` edges exactly as ``save_document`` does. ``doc_update``'s
        ``summary`` and ``embedding`` replace the document row's own; every other key is merged
        into its provenance (``chunks``, ``chars``). False when it is not the user's document."""
        if not user_id:
            raise ValueError("replace_document_text requires a user_id")
        update = dict(doc_update)
        summary = update.pop("summary", None)
        embedding = update.pop("embedding", None)
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            found = (
                await s.execute(
                    text(
                        "SELECT 1 FROM kg_nodes WHERE id = :id AND user_id = :user_id "
                        "AND namespace = CAST('domain' AS kg_namespace) "
                        "AND node_type = 'document'"
                    ),
                    {"id": doc_id, "user_id": user_id},
                )
            ).first()
            if not found:
                return False
            await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                    "AND user_id = :user_id AND node_type = 'doc_chunk' AND id IN "
                    "(SELECT source_id FROM kg_edges WHERE target_id = :id "
                    "AND relation = 'PART_OF')"
                ),
                {"id": doc_id, "user_id": user_id},
            )
            sets = ["provenance = provenance || CAST(:p AS jsonb)"]
            params: Dict[str, Any] = {
                "id": doc_id, "user_id": user_id, "p": json.dumps(update),
            }
            if summary is not None:
                sets.append("summary = :summary")
                params["summary"] = (summary or "")[:SUMMARY_CAP]
            if embedding is not None:
                sets.append("embedding = CAST(:embedding AS vector)")
                params["embedding"] = vector_literal(embedding)
            await s.execute(
                text(
                    f"UPDATE kg_nodes SET {', '.join(sets)} WHERE id = :id "
                    "AND user_id = :user_id AND node_type = 'document' "
                    "AND namespace = CAST('domain' AS kg_namespace)"
                ),
                params,
            )
            insert = text(
                """
                INSERT INTO kg_nodes
                    (id, namespace, node_type, label, summary, embedding, provenance, user_id)
                VALUES
                    (:id, CAST('domain' AS kg_namespace), 'doc_chunk', :label, :summary,
                     CAST(:embedding AS vector), CAST(:provenance AS jsonb), :user_id)
                """
            )
            edge = text(
                """
                INSERT INTO kg_edges (source_id, target_id, namespace, relation, provenance)
                VALUES (:source_id, :target_id, CAST('domain' AS kg_namespace), 'PART_OF',
                        CAST(:provenance AS jsonb))
                """
            )
            node_rows: List[Dict[str, Any]] = []
            edge_rows: List[Dict[str, Any]] = []
            for c in chunks:
                cid = uuid.uuid4()
                prov = {**c["provenance"], "doc_id": str(doc_id)}
                node_rows.append(
                    {
                        "id": cid, "label": c["label"][:200],
                        "summary": (c.get("summary") or "")[:SUMMARY_CAP],
                        "embedding": vector_literal(c["embedding"]),
                        "provenance": json.dumps(prov), "user_id": user_id,
                    }
                )
                edge_rows.append(
                    {
                        "source_id": cid, "target_id": doc_id,
                        "provenance": json.dumps({"origin": "document"}),
                    }
                )
            if node_rows:
                await s.execute(insert, node_rows)
                await s.execute(edge, edge_rows)
            return True

    async def list_document_rows(
        self, *, user_id: Optional[str] = None, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Every document row (``id``, ``user_id``, ``filename``, ``provenance``,
        ``chunks``), of one user or of all, for maintenance jobs. Not scoped to a caller."""
        sql = text(
            """
            SELECT id, user_id, label AS filename, provenance,
                   COALESCE((provenance->>'chunks')::int, 0) AS chunks
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace) AND node_type = 'document'
              AND (CAST(:u AS text) IS NULL OR user_id = :u)
            ORDER BY user_id, created_at
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"u": user_id})).mappings().all()
        return [dict(r) for r in rows]

    async def list_documents(
        self, user_id: str, *, collection: Optional[str] = None,
        source: Optional[str] = None, kind: Optional[str] = None, session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's documents (their own, and those in collections of teams they belong to), newest first: id, filename, chunks, chars, uploaded_at,
        collection_id, team_id, team_name, uploader, owner_id, stored, bytes, ext, source, reviewed, chat_id. ``collection``: None =
        all, ``"unsorted"``, or a collection id. ``source``: None, ``"uploaded"``,
        ``"generated"`` or ``"chat_upload"``. ``kind``: None or ``"plan"`` (plans only; every
        row has ``kind``, ``plan_status``, ``steps`` and ``active_chat_id``, None for non-plans)."""
        if not user_id:
            raise ValueError("list_documents requires a user_id")
        params: Dict[str, Any] = {"user_id": user_id}
        cond = ""
        if collection == "unsorted":
            cond = "AND COALESCE(provenance->>'collection_id', '') = ''"
        elif collection:
            cond = "AND provenance->>'collection_id' = :cid"
            params["cid"] = str(collection)
        if source in ("uploaded", "generated", "chat_upload"):
            cond += " AND COALESCE(provenance->>'source', 'uploaded') = :source"
            params["source"] = source
        if kind == "plan":
            cond += " AND provenance->>'kind' = 'plan'"
        # only the latest version of a plan is a document of its own; older versions and
        # unapproved proposals (see plans.py) are reached through the plan
        cond += _LATEST_ONLY
        sql = text(
            f"""
            SELECT id, label AS filename,
                   COALESCE((provenance->>'chunks')::int, 0) AS chunks,
                   COALESCE((provenance->>'chars')::int, 0) AS chars,
                   COALESCE(provenance->>'uploaded_at', created_at::text) AS uploaded_at,
                   COALESCE(provenance->>'source', 'uploaded') AS source,
                   CASE WHEN COALESCE(provenance->>'source', 'uploaded') = 'generated'
                        THEN COALESCE((provenance->>'reviewed')::boolean, false) END AS reviewed,
                   provenance->>'chat_id' AS chat_id,
                   COALESCE(provenance->'chat_ids', '[]'::jsonb) AS chat_ids,
                   provenance->>'kind' AS kind,
                   provenance->>'title' AS title,
                   provenance->>'goal' AS goal,
                   provenance->>'plan_status' AS plan_status,
                   provenance->'steps' AS steps,
                   provenance->>'active_chat_id' AS active_chat_id,
                   provenance->>'plan_id' AS plan_id,
                   provenance->>'plan_author' AS plan_author,
                   CASE WHEN provenance->>'source' = 'chat_upload'
                        THEN COALESCE((provenance->>'kept')::boolean, false) END AS kept,
                   NULLIF(provenance->>'collection_id', '') AS collection_id,
                   COALESCE((provenance->>'stored')::boolean, false) AS stored,
                   (provenance->>'bytes')::bigint AS bytes,
                   provenance->>'ext' AS ext,
                   {_TEAM_COLS}
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND {_doc_visible()} AND node_type = 'document' {cond}
            ORDER BY created_at DESC, id
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def get_document(
        self, user_id: str, doc_id: uuid.UUID, *, owner_only: bool = False, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """One document the caller may read (list item fields plus ``doc_hash``), or None: their own,
        or one in a collection of a team they belong to. ``owner_only``: only their own rows (write paths)."""
        if not user_id:
            raise ValueError("get_document requires a user_id")
        sql = text(
            _DOC_FULL_SELECT
            + """
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND """
            + ("user_id = :user_id" if owner_only else _doc_visible())
            + """ AND node_type = 'document' AND id = :id
            """
        )
        async with self.session(session) as s:
            row = (await s.execute(sql, {"user_id": user_id, "id": doc_id})).mappings().first()
        return dict(row) if row else None

    async def list_plan_versions(
        self, user_id: str, root_id: uuid.UUID, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Every stored version of one plan (the first version's id is ``root_id``), oldest
        first, as ``get_document`` rows, proposals included."""
        if not user_id:
            raise ValueError("list_plan_versions requires a user_id")
        sql = text(
            _DOC_FULL_SELECT
            + """
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND user_id = :user_id AND node_type = 'document'
              AND provenance->>'kind' = 'plan'
              AND (id = :root OR provenance->>'plan_id' = :sroot)
            ORDER BY created_at, id
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(sql, {"user_id": user_id, "root": root_id, "sroot": str(root_id)})
            ).mappings().all()
        return [dict(r) for r in rows]

    async def list_doc_chunks(
        self, user_id: str, doc_id: uuid.UUID, *, owner_only: bool = False, session: Any = None
    ) -> List[Dict[str, Any]]:
        """The passages of one of the caller's documents, by ``chunk_index`` ascending.
        Rows: ``chunk_index``, ``heading`` (None when absent), ``text``. Only chunks of
        the caller's own (``user_id``) are ever returned."""
        if not user_id:
            raise ValueError("list_doc_chunks requires a user_id")
        if owner_only:
            who = "user_id = :user_id"
        else:  # the chunk's document must be one the caller may read
            who = (
                "EXISTS (SELECT 1 FROM kg_nodes d WHERE d.node_type = 'document' "
                "AND d.id = CAST(kg_nodes.provenance->>'doc_id' AS uuid) AND "
                + _doc_visible("d.") + ")"
            )
        sql = text(
            f"""
            SELECT COALESCE((provenance->>'chunk_index')::int, 0) AS chunk_index,
                   NULLIF(provenance->>'heading', '') AS heading,
                   summary AS text
            FROM kg_nodes
            WHERE namespace = CAST('domain' AS kg_namespace)
              AND {who} AND node_type = 'doc_chunk'
              AND provenance->>'doc_id' = :sid
            ORDER BY COALESCE((provenance->>'chunk_index')::int, 0), id
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"user_id": user_id, "sid": str(doc_id)})).mappings().all()
        return [dict(r) for r in rows]

    async def mark_document_stored(
        self, user_id: str, doc_id: uuid.UUID, info: Dict[str, Any], *, session: Any = None
    ) -> None:
        """Record on a document that its original is now on disk (``stored``, ``bytes``,
        ``ext``, ``mime``)."""
        if not user_id:
            raise ValueError("mark_document_stored requires a user_id")
        async with self.session(session) as s:
            await s.execute(
                text(
                    "UPDATE kg_nodes SET provenance = provenance || CAST(:p AS jsonb) "
                    "WHERE id = :id AND user_id = :user_id AND node_type = 'document' "
                    "AND namespace = CAST('domain' AS kg_namespace)"
                ),
                {"p": json.dumps({**info, "stored": True}), "id": doc_id, "user_id": user_id},
            )

    @_bumps_document_catalog
    async def set_document_reviewed(
        self, user_id: str, doc_id: uuid.UUID, reviewed: bool, *, session: Any = None
    ) -> bool:
        """Mark one of the caller's GENERATED documents reviewed (or not). False when it
        is not a generated document of the caller's."""
        if not user_id:
            raise ValueError("set_document_reviewed requires a user_id")
        patch = {"reviewed": bool(reviewed)}
        if reviewed:
            patch["reviewed_at"] = datetime.now(timezone.utc).isoformat()
        sql = (
            "UPDATE kg_nodes SET provenance = provenance || CAST(:p AS jsonb)"
            + ("" if reviewed else " - 'reviewed_at'")
            + " WHERE id = :id AND user_id = :user_id AND node_type = 'document' "
            "AND namespace = CAST('domain' AS kg_namespace) "
            "AND provenance->>'source' = 'generated'"
        )
        async with self.session(session) as s:
            return bool(
                (await s.execute(text(sql), {"p": json.dumps(patch), "id": doc_id, "user_id": user_id})).rowcount
            )

    @_bumps_document_catalog
    async def update_document_provenance(
        self,
        user_id: str,
        doc_id: uuid.UUID,
        change: Any,
        *,
        kind: Optional[str] = None,
        session: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Read-modify-write the provenance of one of the caller's documents under a row
        lock. ``change(provenance)`` returns the keys to merge in (a dict, or None for no
        change); a key whose value is None is removed. ``kind`` restricts it to documents
        of that provenance kind (``"plan"``). Returns the new provenance, or None when
        the document is not the caller's (or not of that kind)."""
        if not user_id:
            raise ValueError("update_document_provenance requires a user_id")
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT provenance FROM kg_nodes WHERE id = :id AND user_id = :user_id "
                        "AND node_type = 'document' AND namespace = CAST('domain' AS kg_namespace) "
                        "FOR UPDATE"
                    ),
                    {"id": doc_id, "user_id": user_id},
                )
            ).mappings().first()
            if row is None:
                return None
            prov = row["provenance"]
            if isinstance(prov, str):
                prov = json.loads(prov)
            prov = dict(prov or {})
            if kind and prov.get("kind") != kind:
                return None
            patch = change(prov)
            if not patch:
                return prov
            for key, value in patch.items():
                if key == "collection_id":  # filing is set only by set_document_collection / ingest
                    continue
                if value is None:
                    prov.pop(key, None)
                else:
                    prov[key] = value
            await s.execute(
                text("UPDATE kg_nodes SET provenance = CAST(:p AS jsonb) WHERE id = :id"),
                {"p": json.dumps(prov), "id": doc_id},
            )
            return prov

    async def find_plan_for_chat(
        self, user_id: str, chat_id: str, *, session: Any = None
    ) -> Optional[uuid.UUID]:
        """The id of the caller's plan whose active chat is ``chat_id`` (a task thread
        suffix is ignored), or None."""
        if not user_id or not chat_id:
            return None
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND user_id = :user_id AND node_type = 'document' "
                        "AND provenance->>'kind' = 'plan' AND provenance->>'active_chat_id' = :chat "
                        "AND COALESCE(provenance->>'superseded_by', '') = '' "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"user_id": user_id, "chat": str(chat_id).split(":task:", 1)[0]},
                )
            ).first()
        return row[0] if row else None

    async def find_finished_plan_for_chat(
        self, user_id: str, chat_id: str, within_seconds: int = 600, *, session: Any = None
    ) -> Optional[uuid.UUID]:
        """The id of the caller's plan that ``chat_id`` ran and that finished (``done``) within the last
        ``within_seconds`` seconds, or None. For the per-turn context of the chat that just finished it."""
        if not user_id or not chat_id:
            return None
        base = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND user_id = :user_id AND node_type = 'document' "
                        "AND provenance->>'kind' = 'plan' AND provenance->>'plan_status' = 'done' "
                        "AND COALESCE(provenance->>'superseded_by', '') = '' "
                        "AND COALESCE(provenance->>'proposed_for', '') = '' "
                        "AND provenance->>'finished_at' IS NOT NULL "
                        "AND (provenance->>'finished_at')::timestamptz >= now() - make_interval(secs => :secs) "
                        "AND provenance->'chats' @> CAST(:chats AS jsonb) "
                        "ORDER BY (provenance->>'finished_at')::timestamptz DESC LIMIT 1"
                    ),
                    {"user_id": user_id, "secs": int(within_seconds), "chats": json.dumps([{"chat_id": base}])},
                )
            ).first()
        return row[0] if row else None

    @_bumps_document_catalog_of_chat
    async def delete_generated_documents_for_chat(
        self, chat_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Delete the UNREVIEWED generated documents (and their passages) written in this
        chat or one of its task threads (chat ids are unique, so any user's). Reviewed ones
        stay. Returns ``[{user_id, doc_hash}]`` of the removed documents so the caller can
        delete their originals."""
        if not chat_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        """
                        DELETE FROM kg_nodes
                        WHERE namespace = CAST('domain' AS kg_namespace)
                          AND node_type = 'document'
                          AND provenance->>'source' = 'generated'
                          AND COALESCE((provenance->>'reviewed')::boolean, false) = false
                          AND provenance->>'chat_id' = :chat
                        RETURNING id, user_id, provenance->>'doc_hash' AS doc_hash
                        """
                    ),
                    {"chat": chat_id},
                )
            ).mappings().all()
            for r in rows:  # edges cascade; the passages are separate rows
                await s.execute(
                    text(
                        "DELETE FROM kg_nodes WHERE node_type = 'doc_chunk' "
                        "AND user_id = :u AND provenance->>'doc_id' = :d"
                    ),
                    {"u": r["user_id"], "d": str(r["id"])},
                )
        return [{"user_id": r["user_id"], "doc_hash": r["doc_hash"]} for r in rows]

    @_bumps_document_catalog
    async def add_document_chat(
        self, user_id: str, doc_id: uuid.UUID, chat_id: str, *, session: Any = None
    ) -> bool:
        """Record that a chat attached this (chat_upload) document too. True when the
        document exists (whether or not the chat was already recorded), False when it does
        not (e.g. it was purged meanwhile)."""
        if not user_id:
            raise ValueError("add_document_chat requires a user_id")
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    """
                    UPDATE kg_nodes SET provenance = CASE
                        WHEN COALESCE(provenance->'chat_ids', '[]'::jsonb)
                             @> jsonb_build_array(CAST(:c AS text)) THEN provenance
                        ELSE jsonb_set(provenance, '{chat_ids}',
                            COALESCE(provenance->'chat_ids', '[]'::jsonb) || to_jsonb(CAST(:c AS text)))
                        END
                    WHERE id = :id AND user_id = :u AND node_type = 'document'
                      AND provenance->>'source' = 'chat_upload'
                    """
                ),
                {"c": chat_id, "id": doc_id, "u": user_id},
            )
            return bool(res.rowcount)

    async def count_chat_uploads(self, user_id: str, *, session: Any = None) -> int:
        """Unkept chat attachments the user holds (the ones the chat-upload cap counts)."""
        if not user_id:
            raise ValueError("count_chat_uploads requires a user_id")
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('domain' AS kg_namespace) "
                            "AND user_id = :u AND node_type = 'document' "
                            "AND provenance->>'source' = 'chat_upload' "
                            "AND COALESCE((provenance->>'kept')::boolean, false) = false"
                        ),
                        {"u": user_id},
                    )
                ).scalar()
                or 0
            )

    async def chat_upload_ids_for_user(self, user_id: str, *, session: Any = None) -> List[str]:
        """Ids of all the user's chat-upload documents (their history link nodes share them)."""
        if not user_id:
            raise ValueError("chat_upload_ids_for_user requires a user_id")
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND user_id = :u AND node_type = 'document' "
                        "AND provenance->>'source' = 'chat_upload'"
                    ),
                    {"u": user_id},
                )
            ).all()
        return [str(r[0]) for r in rows]

    @_bumps_document_catalog
    async def set_document_kept(
        self, user_id: str, doc_id: uuid.UUID, kept: bool, *, session: Any = None
    ) -> bool:
        """Keep (or un-keep) one of the caller's CHAT UPLOADS. False when it is not one."""
        if not user_id:
            raise ValueError("set_document_kept requires a user_id")
        patch = {"kept": bool(kept)}
        if kept:
            patch["kept_at"] = datetime.now(timezone.utc).isoformat()
        sql = (
            "UPDATE kg_nodes SET provenance = provenance || CAST(:p AS jsonb)"
            + ("" if kept else " - 'kept_at'")
            + " WHERE id = :id AND user_id = :u AND node_type = 'document' "
            "AND namespace = CAST('domain' AS kg_namespace) "
            "AND provenance->>'source' = 'chat_upload'"
        )
        async with self.session(session) as s:
            return bool(
                (await s.execute(text(sql), {"p": json.dumps(patch), "id": doc_id, "u": user_id})).rowcount
            )

    @_bumps_document_catalog_of_chat
    async def delete_chat_uploads_for_chat(
        self, chat_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Drop this chat from the non-kept chat uploads attached to it. A document no
        other chat still references is deleted (with its passages); one that other chats
        reference only loses this chat from ``chat_ids``. Kept documents are never touched.
        Returns ``[{id, user_id, doc_hash}]`` of the deleted ones (for their originals
        and history link nodes)."""
        if not chat_id:
            return []
        gone: List[Dict[str, Any]] = []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        """
                        SELECT id, user_id, provenance FROM kg_nodes
                        WHERE namespace = CAST('domain' AS kg_namespace)
                          AND node_type = 'document'
                          AND provenance->>'source' = 'chat_upload'
                          AND COALESCE((provenance->>'kept')::boolean, false) = false
                          AND COALESCE(provenance->'chat_ids', '[]'::jsonb)
                              @> jsonb_build_array(CAST(:c AS text))
                        FOR UPDATE
                        """
                    ),
                    {"c": chat_id},
                )
            ).mappings().all()
            for r in rows:
                prov = r["provenance"] or {}
                left = [c for c in (prov.get("chat_ids") or []) if c != chat_id]
                if left:
                    await s.execute(
                        text(
                            "UPDATE kg_nodes SET provenance = jsonb_set(provenance, '{chat_ids}', "
                            "CAST(:l AS jsonb)) WHERE id = :id"
                        ),
                        {"l": json.dumps(left), "id": r["id"]},
                    )
                    continue
                await s.execute(
                    text(
                        "DELETE FROM kg_nodes WHERE node_type = 'doc_chunk' "
                        "AND user_id = :u AND provenance->>'doc_id' = :d"
                    ),
                    {"u": r["user_id"], "d": str(r["id"])},
                )
                await s.execute(text("DELETE FROM kg_nodes WHERE id = :id"), {"id": r["id"]})
                gone.append({"id": str(r["id"]), "user_id": r["user_id"], "doc_hash": prov.get("doc_hash")})
        return gone

    @_bumps_document_catalog
    async def set_document_collection(
        self, user_id: str, doc_id: uuid.UUID, collection_id: Optional[uuid.UUID],
        *, session: Any = None,
    ) -> bool:
        """Move one of the caller's documents into a collection (None = Unsorted). The
        caller checks that the collection is theirs. False when the document is not."""
        if not user_id:
            raise ValueError("set_document_collection requires a user_id")
        async with self.session(session) as s:
            if collection_id is None:
                sql = (
                    "UPDATE kg_nodes SET provenance = provenance - 'collection_id' "
                    "WHERE id = :id AND user_id = :user_id AND node_type = 'document' "
                    "AND namespace = CAST('domain' AS kg_namespace)"
                )
                params: Dict[str, Any] = {"id": doc_id, "user_id": user_id}
            else:
                sql = (
                    "UPDATE kg_nodes SET provenance = provenance || "
                    "jsonb_build_object('collection_id', CAST(:cid AS text)) "
                    "WHERE id = :id AND user_id = :user_id AND node_type = 'document' "
                    "AND namespace = CAST('domain' AS kg_namespace)"
                )
                params = {"id": doc_id, "user_id": user_id, "cid": str(collection_id)}
            return bool((await s.execute(text(sql), params)).rowcount)

    # -- document collections (table document_collections, see migration 024) -------

    @staticmethod
    def _collection_row(r: Any) -> Dict[str, Any]:
        d = dict(r)
        d.setdefault("documents", 0)
        return d

    async def list_collections(
        self, user_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """The caller's collections, then those of the teams they belong to (by team name,
        then name): id, name, documents (count), created_at, team_id, team_name (None for a
        personal collection)."""
        if not user_id:
            raise ValueError("list_collections requires a user_id")
        sql = text(
            """
            SELECT c.id, c.name, c.created_at, c.team_id, t.name AS team_name,
                   (SELECT count(*) FROM kg_nodes n
                    WHERE n.namespace = CAST('domain' AS kg_namespace)
                      AND n.node_type = 'document'
                      AND n.provenance->>'collection_id' = CAST(c.id AS text)) AS documents
            FROM document_collections c
            LEFT JOIN teams t ON t.id = c.team_id
            WHERE (c.team_id IS NULL AND c.user_id = :user_id)
               OR c.team_id IN (SELECT tm.team_id FROM team_members tm WHERE tm.user_id = :user_id)
            ORDER BY (c.team_id IS NOT NULL), lower(t.name), lower(c.name), c.id
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"user_id": user_id})).mappings().all()
        return [self._collection_row(r) for r in rows]

    async def get_collection(
        self, user_id: str, collection_id: uuid.UUID, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """A collection the caller can read (their own, or a team's they belong to)."""
        if not user_id:
            raise ValueError("get_collection requires a user_id")
        for c in await self.list_collections(user_id, session=session):
            if c["id"] == collection_id:
                return c
        return None

    async def list_team_collections(
        self, team_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """A team's collections with document counts (no visibility check: the caller is a
        member of the team or holds ``teams.manage``)."""
        sql = text(
            """
            SELECT c.id, c.name, c.created_at, c.team_id, t.name AS team_name,
                   (SELECT count(*) FROM kg_nodes n
                    WHERE n.namespace = CAST('domain' AS kg_namespace)
                      AND n.node_type = 'document'
                      AND n.provenance->>'collection_id' = CAST(c.id AS text)) AS documents
            FROM document_collections c JOIN teams t ON t.id = c.team_id
            WHERE c.team_id = :t ORDER BY lower(c.name), c.id
            """
        )
        async with self.session(session) as s:
            rows = (await s.execute(sql, {"t": team_id})).mappings().all()
        return [self._collection_row(r) for r in rows]

    async def get_collection_any(
        self, collection_id: uuid.UUID, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """One collection with no visibility check (id, name, user_id, team_id): callers
        authorise from ``team_id`` themselves."""
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT c.id, c.name, c.user_id, c.team_id, t.name AS team_name "
                        "FROM document_collections c LEFT JOIN teams t ON t.id = c.team_id "
                        "WHERE c.id = :id"
                    ),
                    {"id": collection_id},
                )
            ).mappings().first()
        return dict(row) if row else None

    async def create_collection(
        self, user_id: str, name: str, *, team_id: Optional[str] = None, session: Any = None
    ) -> Dict[str, Any]:
        """Create a collection (a team's with ``team_id``; the caller must already hold
        ``team.documents.write`` there); ``CollectionNameTaken`` when the user (or the team) has
        one with this name (case-insensitive)."""
        if not user_id:
            raise ValueError("create_collection requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", team_id or user_id, private=True, session=s)
            if await self._collection_named(s, user_id, name, team_id=team_id):
                raise CollectionNameTaken(name)
            row = (
                await s.execute(
                    text(
                        "INSERT INTO document_collections (user_id, name, team_id) VALUES (:u, :n, :t) "
                        "RETURNING id, name, created_at, team_id"
                    ),
                    {"u": user_id, "n": name, "t": team_id},
                )
            ).mappings().one()
        out = {**dict(row), "documents": 0, "team_name": None}
        if team_id:
            teams = await self.collection_teams([row["id"]])
            out["team_name"] = (teams.get(str(row["id"])) or {}).get("team_name")
        return out

    @staticmethod
    async def _collection_named(
        s: Any, user_id: str, name: str, exclude: Any = None, team_id: Optional[str] = None
    ) -> bool:
        scope = "team_id = :t" if team_id else "team_id IS NULL AND user_id = :u"
        row = (
            await s.execute(
                text(
                    f"SELECT id FROM document_collections WHERE {scope} "
                    "AND lower(name) = lower(:n) AND (CAST(:x AS uuid) IS NULL OR id <> CAST(:x AS uuid))"
                ),
                {"u": user_id, "n": name, "t": team_id, "x": str(exclude) if exclude else None},
            )
        ).first()
        return row is not None

    @_bumps_document_catalog
    async def rename_collection(
        self, user_id: str, collection_id: uuid.UUID, name: str, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Rename one of the caller's PERSONAL collections; None when it is not theirs,
        ``CollectionNameTaken`` on a duplicate name."""
        if not user_id:
            raise ValueError("rename_collection requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            if await self._collection_named(s, user_id, name, exclude=collection_id):
                raise CollectionNameTaken(name)
            done = (
                await s.execute(
                    text(
                        "UPDATE document_collections SET name = :n "
                        "WHERE id = :id AND user_id = :u AND team_id IS NULL"
                    ),
                    {"n": name, "id": collection_id, "u": user_id},
                )
            ).rowcount
        return await self.get_collection(user_id, collection_id) if done else None

    async def rename_team_collection(
        self, team_id: str, collection_id: uuid.UUID, name: str, *, session: Any = None
    ) -> bool:
        """Rename a team's collection (the caller checked ``team.documents.write``); False when
        the team has no such collection, ``CollectionNameTaken`` on a duplicate name."""
        async with self.session(session) as s:
            await self.lock_scope("domain", team_id, private=True, session=s)
            if await self._collection_named(s, "", name, exclude=collection_id, team_id=team_id):
                raise CollectionNameTaken(name)
            done = (
                await s.execute(
                    text("UPDATE document_collections SET name = :n WHERE id = :id AND team_id = :t"),
                    {"n": name, "id": collection_id, "t": team_id},
                )
            ).rowcount
        await self.bump_team_catalogs(team_id)
        return bool(done)

    @_bumps_document_catalog
    async def delete_collection(
        self, user_id: str, collection_id: uuid.UUID, *, session: Any = None
    ) -> Optional[int]:
        """Delete one of the caller's PERSONAL collections; its documents become Unsorted.
        Returns how many documents moved, or None when it is not the caller's."""
        if not user_id:
            raise ValueError("delete_collection requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            gone = (
                await s.execute(
                    text(
                        "DELETE FROM document_collections "
                        "WHERE id = :id AND user_id = :u AND team_id IS NULL"
                    ),
                    {"id": collection_id, "u": user_id},
                )
            ).rowcount
            if not gone:
                return None
            moved = (
                await s.execute(
                    text(
                        "UPDATE kg_nodes SET provenance = provenance - 'collection_id' "
                        "WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND user_id = :u AND node_type = 'document' "
                        "AND provenance->>'collection_id' = :cid"
                    ),
                    {"u": user_id, "cid": str(collection_id)},
                )
            ).rowcount
            return int(moved or 0)

    # -- team collections: removal, counts and catalog refresh -----------------------

    async def team_document_stats(self, team_id: str, *, session: Any = None) -> Dict[str, int]:
        """``{collections, documents}`` a team holds (what deleting the team would remove)."""
        async with self.session(session) as s:
            collections = (
                await s.execute(
                    text("SELECT count(*) FROM document_collections WHERE team_id = :t"),
                    {"t": team_id},
                )
            ).scalar() or 0
            documents = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM kg_nodes n WHERE n.namespace = CAST('domain' AS kg_namespace) "
                        "AND n.node_type = 'document' AND n.provenance->>'collection_id' IN "
                        "(SELECT CAST(c.id AS text) FROM document_collections c WHERE c.team_id = :t)"
                    ),
                    {"t": team_id},
                )
            ).scalar() or 0
        return {"collections": int(collections), "documents": int(documents)}

    async def delete_team_collections(
        self, team_id: str, collection_id: Optional[uuid.UUID] = None, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Delete a team's collection (or every one of the team) AND the documents and passages
        in it, whoever uploaded them. Returns ``{collections, documents, files: [{user_id,
        doc_hash}]}`` (the originals the caller removes from disk), or None when ``collection_id``
        is given and is not the team's. Catalogs of the team's members are retired."""
        members = await self._team_member_ids(team_id, session=session)
        async with self.session(session) as s:
            await self.lock_scope("domain", team_id, private=True, session=s)
            params: Dict[str, Any] = {"t": team_id}
            only = ""
            if collection_id is not None:
                only = " AND c.id = :cid"
                params["cid"] = collection_id
            ids = [
                str(r[0])
                for r in (
                    await s.execute(
                        text(f"SELECT c.id FROM document_collections c WHERE c.team_id = :t{only}"),
                        params,
                    )
                ).all()
            ]
            if collection_id is not None and not ids:
                return None
            docs = (
                await s.execute(
                    text(
                        "SELECT id, user_id, provenance->>'doc_hash' AS doc_hash FROM kg_nodes "
                        "WHERE namespace = CAST('domain' AS kg_namespace) AND node_type = 'document' "
                        "AND provenance->>'collection_id' = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
            ).mappings().all()
            doc_ids = [str(d["id"]) for d in docs]
            if doc_ids:
                await s.execute(
                    text(
                        "DELETE FROM kg_nodes WHERE namespace = CAST('domain' AS kg_namespace) "
                        "AND node_type IN ('document', 'doc_chunk') "
                        "AND (CAST(id AS text) = ANY(:d) OR provenance->>'doc_id' = ANY(:d))"
                    ),
                    {"d": doc_ids},
                )
            if ids:
                await s.execute(
                    text("DELETE FROM document_collections WHERE CAST(id AS text) = ANY(:ids)"),
                    {"ids": ids},
                )
        for uid in members:
            await asyncio.to_thread(_document_catalog.invalidate_catalog, uid)
        return {
            "collections": len(ids),
            "documents": len(doc_ids),
            "files": [
                {"user_id": d["user_id"], "doc_hash": d["doc_hash"]} for d in docs if d["doc_hash"]
            ],
        }

    async def _team_member_ids(self, team_id: str, *, session: Any = None) -> List[str]:
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text("SELECT user_id FROM team_members WHERE team_id = :t"), {"t": team_id}
                )
            ).all()
        return [str(r[0]) for r in rows]

    async def bump_team_catalogs(self, team_id: str) -> None:
        """Retire the cached per-turn document catalog of every member of the team."""
        for uid in await self._team_member_ids(team_id):
            await asyncio.to_thread(_document_catalog.invalidate_catalog, uid)

    async def get_or_create_collection(
        self, user_id: str, name: str, *, session: Any = None
    ) -> Dict[str, Any]:
        for c in await self.list_collections(user_id, session=session):
            if not c.get("team_id") and c["name"].lower() == name.lower():
                return c
        try:
            return await self.create_collection(user_id, name, session=session)
        except CollectionNameTaken:  # created meanwhile
            for c in await self.list_collections(user_id, session=session):
                if not c.get("team_id") and c["name"].lower() == name.lower():
                    return c
            raise

    @_bumps_document_catalog
    async def delete_collections_for_user(self, user_id: str, *, session: Any = None) -> int:
        if not user_id:
            raise ValueError("delete_collections_for_user requires a user_id")
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text("DELETE FROM document_collections WHERE user_id = :u AND team_id IS NULL"),
                        {"u": user_id},
                    )
                ).rowcount
                or 0
            )

    @_bumps_document_catalog
    async def delete_document(
        self, user_id: str, doc_id: uuid.UUID, *, session: Any = None
    ) -> bool:
        """Delete one of the caller's documents and its chunks (edges cascade).
        False when it is not the caller's (or does not exist)."""
        if not user_id:
            raise ValueError("delete_document requires a user_id")
        async with self.session(session) as s:
            await self.lock_scope("domain", user_id, private=True, session=s)
            found = (
                await s.execute(
                    text(
                        "SELECT 1 FROM kg_nodes WHERE id = :id AND user_id = :user_id "
                        "AND namespace = CAST('domain' AS kg_namespace) "
                        "AND node_type = 'document'"
                    ),
                    {"id": doc_id, "user_id": user_id},
                )
            ).first()
            if not found:
                return False
            await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE user_id = :user_id "
                    "AND namespace = CAST('domain' AS kg_namespace) "
                    "AND node_type IN ('document', 'doc_chunk') "
                    "AND (id = :id OR provenance->>'doc_id' = :sid)"
                ),
                {"user_id": user_id, "id": doc_id, "sid": str(doc_id)},
            )
            return True

    async def search_doc_chunks(
        self,
        user_id: str,
        embedding: Sequence[float],
        query: str = "",
        *,
        k: int = 6,
        min_similarity: float = 0.0,
        mode: str = "hybrid",
        collection: Optional[str] = None,
        include_generated: bool = False,
        chat_id: Optional[str] = None,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The caller's OWN document chunks (never another user's).

        ``mode="vector"``: cosine ranking, only chunks at ``min_similarity`` or better.
        ``mode="hybrid"``: reciprocal rank fusion (k=60) of that vector ranking and a
        full-text ranking (``websearch_to_tsquery('english', query)`` against
        ``to_tsvector('english', summary)``, the expression of ``idx_kg_doc_chunk_fts``),
        each candidate list ~4x ``k``. Full-text hits are kept below the similarity floor
        (exact terms such as ticket ids). Rows: id, label, summary, provenance,
        similarity, fts_rank (None when not a full-text hit), score (fused, or the
        similarity in vector mode), plus the chunk's document: collection_id (None = Unsorted),
        source, reviewed, chat_id, written (its upload/creation time);
        generated documents that are not reviewed are left out unless ``include_generated``;
        chat uploads are found only when kept or attached to ``chat_id`` (hit fields ``kept``,
        ``attached_here``);
        best first. ``collection``: None = every document, ``"unsorted"``, or a collection
        id (chunks are joined to their document; no collection id lives on a chunk)."""
        if not user_id:
            raise ValueError("search_doc_chunks requires a user_id")
        if mode not in ("vector", "hybrid"):
            raise ValueError(f"unknown search mode {mode!r}")
        k = max(1, int(k))
        params: Dict[str, Any] = {
            "embedding": vector_literal(embedding), "user_id": user_id,
            "min_similarity": min_similarity, "k": k, "n": 4 * k,
            # full-text-only hits must still be at least this similar (keyword noise)
            "fts_floor": min_similarity * _doc_fts_floor_factor(),
        }
        # relaxed_order iterative scan keeps the filtered (user, doc_chunk) HNSW search
        # from coming back short; ordering is restored by the explicit ORDER BY below.
        conds: List[str] = []
        if collection == "unsorted":
            conds.append("COALESCE(d.provenance->>'collection_id', '') = ''")
        elif collection:
            conds.append("d.provenance->>'collection_id' = :collection")
            params["collection"] = str(collection)
        # visibility: uploads; generated documents once reviewed (or when asked for); chat
        # uploads that are kept or attached to THIS chat
        conds.append(
            "(COALESCE(d.provenance->>'source', 'uploaded') NOT IN ('generated', 'chat_upload') "
            "OR (d.provenance->>'source' = 'generated' AND (:include_generated "
            "OR COALESCE((d.provenance->>'reviewed')::boolean, false))) "
            "OR (d.provenance->>'source' = 'chat_upload' AND ("
            "COALESCE((d.provenance->>'kept')::boolean, false) "
            "OR (CAST(:chat AS text) IS NOT NULL AND COALESCE(d.provenance->'chat_ids', '[]'::jsonb) "
            "@> jsonb_build_array(CAST(:chat AS text))))))"
        )
        conds.append(_LATEST_ONLY_D.replace(" AND ", "", 1))
        params["include_generated"] = bool(include_generated)
        params["chat"] = chat_id
        coll_sql = _DOC_IN_COLLECTION.format(cond=" AND ".join(conds)) if conds else ""
        vec_cte = """
            SELECT id, sim, row_number() OVER (ORDER BY sim DESC, id) AS rn FROM (
                SELECT id, 1 - (embedding <=> CAST(:embedding AS vector)) AS sim
                FROM kg_nodes
                WHERE namespace = CAST('domain' AS kg_namespace)
                  AND node_type = 'doc_chunk' AND __CHUNK_OWNER__
                  AND embedding IS NOT NULL __COLL__
                ORDER BY embedding <=> CAST(:embedding AS vector)
                LIMIT :n
            ) cand WHERE sim >= :min_similarity
        """.replace("__COLL__", coll_sql).replace("__CHUNK_OWNER__", _CHUNK_OWNER)
        cols = (
            "n.id, n.label, n.summary, n.provenance, "
            "(SELECT d.provenance FROM kg_nodes d "
            "WHERE d.id = CAST(n.provenance->>'doc_id' AS uuid)) AS doc_provenance, "
            "CASE WHEN n.embedding IS NULL THEN NULL "
            "ELSE 1 - (n.embedding <=> CAST(:embedding AS vector)) END AS similarity"
        )
        q = " ".join((query or "").split())
        if mode == "vector" or not q:
            sql = text(
                f"""
                WITH v AS ({vec_cte})
                SELECT {cols}, NULL::double precision AS fts_rank,
                       v.sim AS score
                FROM v JOIN kg_nodes n ON n.id = v.id
                ORDER BY v.sim DESC, n.id
                LIMIT :k
                """
            )
        else:
            params["q"] = q
            sql = text(
                f"""
                WITH v AS ({vec_cte}),
                f AS (
                    SELECT id,
                           ts_rank_cd(to_tsvector('english', coalesce(summary, '')),
                                      websearch_to_tsquery('english', :q)) AS fts_rank,
                           row_number() OVER (
                               ORDER BY ts_rank_cd(to_tsvector('english', coalesce(summary, '')),
                                                   websearch_to_tsquery('english', :q)) DESC, id
                           ) AS rn
                    FROM kg_nodes
                    WHERE namespace = CAST('domain' AS kg_namespace)
                      AND node_type = 'doc_chunk' AND {_CHUNK_OWNER}
                      AND to_tsvector('english', coalesce(summary, ''))
                          @@ websearch_to_tsquery('english', :q)
                      AND (embedding IS NULL OR
                           1 - (embedding <=> CAST(:embedding AS vector)) >= :fts_floor)
                      {coll_sql}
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
                logger.debug("hnsw iterative scan unavailable", exc_info=True)
            rows = (await s.execute(sql, params)).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            dp = d.pop("doc_provenance", None) or {}
            generated = dp.get("source") == "generated"
            upload = dp.get("source") == "chat_upload"
            d["collection_id"] = dp.get("collection_id") or None
            d["source"] = "generated" if generated else "chat_upload" if upload else "uploaded"
            d["reviewed"] = bool(dp.get("reviewed")) if generated else None
            d["kept"] = bool(dp.get("kept")) if upload else None
            d["attached_here"] = bool(upload and chat_id and chat_id in (dp.get("chat_ids") or []))
            d["chat_id"] = dp.get("chat_id") if (generated or upload) else None
            d["written"] = dp.get("uploaded_at")
            d["kind"] = dp.get("kind")
            d["plan_status"] = dp.get("plan_status") if dp.get("kind") == "plan" else None
            out.append(d)
        teams = await self.collection_teams(
            {d["collection_id"] for d in out if d.get("collection_id")}, session=session
        )
        for d in out:
            t = teams.get(str(d.get("collection_id")))
            d["team_id"] = t["team_id"] if t else None
            d["team_name"] = t["team_name"] if t else None
        return out

    async def collection_teams(
        self, collection_ids: Any, *, session: Any = None
    ) -> Dict[str, Dict[str, Any]]:
        """``{collection id: {team_id, team_name}}`` for those of the given collections that
        belong to a team (no visibility check: callers pass ids they already filtered)."""
        ids = [str(c) for c in collection_ids or [] if c]
        if not ids:
            return {}
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT CAST(c.id AS text) AS id, c.team_id, t.name AS team_name "
                        "FROM document_collections c JOIN teams t ON t.id = c.team_id "
                        "WHERE CAST(c.id AS text) = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
            ).mappings().all()
        return {r["id"]: {"team_id": r["team_id"], "team_name": r["team_name"]} for r in rows}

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
            # A team note is only ever linked to notes of its own team (the DB trigger is the
            # backstop; this check gives the readable error first).
            await self.check_edge_teams(source_id, target_id, session=s)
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
              AND node_type NOT IN ('entity', 'finding', 'document', 'doc_chunk', 'chat_chunk')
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
                  AND n.node_type NOT IN ('finding', 'document', 'doc_chunk', 'chat_chunk')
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


    # -- self namespace (Sparky's model of itself, one per user) -------------------

    async def count_self_nodes(self, user_id: str, *, session: Any = None) -> int:
        """Self nodes ``user_id`` holds (the per-user cap counts these); retired
        ones are not counted."""
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('self' AS kg_namespace) "
                            "AND user_id = :user_id "
                            "AND (provenance->'self'->'retired') IS NULL"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar()
                or 0
            )

    async def count_recent_reflections(
        self, user_id: str, hours: int = 24, *, session: Any = None
    ) -> int:
        """Reflections (opinion, interest, trait, value) ``user_id`` created in the
        last ``hours`` hours (by ``created_at``): the rolling per-user limit. Retired
        ones count too (retiring a view must not free a slot)."""
        async with self.session(session) as s:
            return int(
                (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_nodes "
                            "WHERE namespace = CAST('self' AS kg_namespace) "
                            "AND user_id = :user_id AND node_type = ANY(:types) "
                            "AND created_at > now() - make_interval(hours => :hours)"
                        ),
                        {
                            "user_id": user_id,
                            "types": list(REFLECTION_TYPES),
                            "hours": int(hours),
                        },
                    )
                ).scalar()
                or 0
            )

    async def _find_self_label(
        self, user_id: str, node_type: str, label: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """The user's self node of this type whose normalised label equals
        ``label`` (the same view worded the same way merges whatever the
        embedding says)."""
        key = normalize_label(label)
        if not key:
            return []
        sql = text(
            """
            SELECT id, node_type, label, summary, provenance
            FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND user_id = :user_id AND node_type = :node_type
              AND lower(regexp_replace(btrim(label), '\\s+', ' ', 'g')) = :key
            ORDER BY ((provenance->'self'->'retired') IS NOT NULL), created_at LIMIT 1
            """
        )
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    sql, {"user_id": user_id, "node_type": node_type, "key": key}
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def find_self_near_duplicate(
        self,
        user_id: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        *,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """The user's own self node of the SAME type that says the same thing in
        other words: cosine above ``self_dup_threshold()`` AND the wording agrees on
        negation, numbers and contrary words (``same_view_guard``). Never another
        user's node, never another type. The nearest such node, as a 1-item list."""
        found = await self.find_similar(
            "self",
            embedding,
            user_id=user_id,
            threshold=self_dup_threshold(),
            limit=5,
            node_types=[node_type],
            session=session,
        )
        mine = " ".join(x for x in (label, summary) if x)
        retired_hit = None
        for row in found:
            theirs = " ".join(x for x in (row.get("label"), row.get("summary")) if x)
            if same_view_guard(mine, theirs):
                if not is_retired(row.get("provenance")):
                    return [row]  # a live match always wins over a retired one
                retired_hit = retired_hit or row
        return [retired_hit] if retired_hit else []

    async def find_self_same_chat(
        self,
        user_id: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        thread_id: Optional[str],
        *,
        session: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """A LIVE self node of this user and kind recorded from the SAME chat as
        ``thread_id`` (any of ``thread_id``, ``sources[]`` or ``self.contribs[]`` of
        its provenance; a task thread counts as its chat) whose cosine is at least
        ``self_same_chat_merge()`` and whose wording agrees (``same_view_guard``).
        Never another user's node, never another kind, never a retired one."""
        if not user_id or not thread_id:
            return None
        if embedding is None or not any(embedding):
            return None  # a zero vector has a NaN cosine, which Postgres ranks highest
        chat = self_chat_of(thread_id)
        if not chat:  # a thread id that is only a task suffix names no chat
            return None
        threshold = self_same_chat_merge()
        found = await self.find_similar(
            "self", embedding, user_id=user_id, threshold=threshold - 1e-9, limit=20,
            node_types=[node_type], session=session,
        )
        mine = " ".join(x for x in (label, summary) if x)
        for row in found:  # nearest first
            if is_retired(row.get("provenance")):
                continue
            if chat not in provenance_chats(row.get("provenance")):
                continue
            theirs = " ".join(x for x in (row.get("label"), row.get("summary")) if x)
            if same_view_guard(mine, theirs):
                return row
        return None

    async def find_self_existing(
        self,
        user_id: str,
        node_type: str,
        label: str,
        summary: str,
        embedding: Sequence[float],
        *,
        session: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """The self node ``upsert_node`` would merge a view into (same wording, else
        a near-duplicate of the same kind), with its provenance; None for a new view."""
        found = await self._find_self_label(user_id, node_type, label, session=session)
        if not found or is_retired(found[0].get("provenance")):
            near = await self.find_self_near_duplicate(
                user_id, node_type, label, summary, embedding, session=session
            )
            if near and (not found or not is_retired(near[0].get("provenance"))):
                found = near
        return found[0] if found else None

    async def list_self(
        self,
        user_id: str,
        *,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """Every self node of ``user_id`` with its evidence summary and ``active``
        flag (another user's nodes are never returned).

        Sorted for display: active first (lessons first, then decayed score),
        then pending ones by recency. ``score`` decays with the node's age since
        its last update (``decay_rate`` per day), like the persona query.
        """
        if not user_id:
            return []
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
              AND user_id = :user_id
              AND node_type = ANY(:types)
            """
        )
        async with self.session(session) as s:
            rows = [
                dict(r)
                for r in (
                    await s.execute(
                        sql,
                        {
                            "decay_rate": decay_rate,
                            "types": list(SELF_NODE_TYPES),
                            "user_id": user_id,
                        },
                    )
                )
                .mappings()
                .all()
            ]
        need = self_min_evidence()
        for row in rows:
            prov = row.get("provenance") or {}
            ev = evidence_summary(prov)
            section = prov.get("self") or {}
            row["evidence_count"] = ev["threads"]
            row["explicit"] = ev["explicit"]
            row["as_of"] = section.get("as_of")
            row["verified"] = bool(section.get("verified"))
            row["safe"] = is_safe_self_text(
                row.get("label"),
                row.get("summary"),
                reflection=row.get("node_type") in REFLECTION_TYPES,
            )
            row["active"] = row["safe"] and evaluate_gate(
                prov, row.get("node_type"), min_evidence=need
            )
            row["origin"] = origin_label(prov)
            row["told_by"] = delegate_told_by(prov)
            row["sightings"] = sighting_dates(prov)
            row["chats"] = sighting_chats(prov)
            row["retired"] = retired_info(prov)
            if row["retired"]:
                # Never active again until restated; ``was_active`` (the gate as it
                # stands: a retired node's evidence no longer changes) decides
                # whether its text may still be shown.
                row["was_active"] = row["active"]
                row["active"] = False
                row["reason"] = ""
                continue
            if not row["safe"]:
                row["reason"] = REASON_SCREEN
            elif not row["active"]:
                row["reason"] = pending_reason(prov, row.get("node_type"), min_evidence=need)
            else:
                row["reason"] = ""
        active = sort_active([r for r in rows if r["active"]])
        pending = sorted(
            [r for r in rows if not r["active"] and not r.get("retired")],
            key=lambda r: r["updated_at"],
            reverse=True,
        )
        retired = sorted(
            [r for r in rows if r.get("retired")],
            key=lambda r: (str(r["retired"].get("at") or ""), r["updated_at"]),
            reverse=True,
        )
        return active + pending + retired

    async def active_self(
        self,
        user_id: str,
        *,
        limit: int = 12,
        view_limit: Optional[int] = None,
        all_views: bool = False,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """ACTIVE self nodes of ``user_id`` (see ``self_model.evaluate_gate``):
        at most ``limit`` lessons / facts (lessons first, then by decayed
        weight) and at most ``view_limit`` reflections (strongest, most recent
        first; ``None`` = ``limit``). With ``all_views`` EVERY active reflection is
        returned in that order, each with its stored ``embedding`` (None when it has
        none), so the prompt can pick per turn which ones fit. Rows that fail the
        safety screen are never returned, whatever is stored."""
        rows = await self.list_self(user_id, decay_rate=decay_rate, session=session)
        if not all_views:
            shown, _over = self._split_by_cap(rows, limit, view_limit)
            return shown
        shown, _over = self._split_by_cap(rows, limit, len(rows))
        ids = [r["id"] for r in shown if r["node_type"] in REFLECTION_TYPES]
        embeddings = await self._embeddings_of(user_id, ids, session=session)
        return [
            {**r, "embedding": embeddings.get(r["id"])}
            if r["node_type"] in REFLECTION_TYPES else r
            for r in shown
        ]

    async def _embeddings_of(
        self, user_id: str, ids: List[Any], *, session: Any = None
    ) -> Dict[Any, List[float]]:
        """Stored embeddings of ``user_id``'s own self nodes ``ids`` (one query)."""
        if not user_id or not ids:
            return {}
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT id, CAST(embedding AS text) AS emb FROM kg_nodes "
                        "WHERE namespace = CAST('self' AS kg_namespace) "
                        "AND user_id = :user_id AND id = ANY(:ids) AND embedding IS NOT NULL"
                    ),
                    {"user_id": user_id, "ids": list(ids)},
                )
            ).mappings().all()
        out: Dict[Any, List[float]] = {}
        for r in rows:
            try:
                out[r["id"]] = [float(x) for x in str(r["emb"]).strip("[]").split(",")]
            except ValueError:
                continue
        return out

    @staticmethod
    def _split_by_cap(
        rows: List[Dict[str, Any]], limit: int, view_limit: Optional[int]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """``(shown, over)``: the active rows the prompt carries (at most ``limit``
        lessons / facts then ``view_limit`` reflections) and the active rows the caps
        leave out."""
        active = [r for r in rows if r["active"]]
        views = view_limit if view_limit is not None else limit
        lessons = [r for r in active if r["node_type"] not in REFLECTION_TYPES]
        reflections = [r for r in active if r["node_type"] in REFLECTION_TYPES]
        # user-explicit first, then the most evidence, then the most recent
        reflections.sort(
            key=lambda r: (
                not r.get("explicit"),
                -int(r.get("evidence_count") or 0),
                -(r["updated_at"].timestamp() if hasattr(r.get("updated_at"), "timestamp") else 0.0),
                str(r["id"]),
            )
        )
        lcut, vcut = max(0, limit), max(0, views)
        return (
            lessons[:lcut] + reflections[:vcut],
            lessons[lcut:] + reflections[vcut:],
        )

    async def inspect_self(
        self,
        user_id: str,
        *,
        limit: int = 12,
        view_limit: Optional[int] = None,
        decay_rate: float = 0.05,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """EVERY self node of ``user_id`` (nobody else's) with a display ``status``:
        ``active`` (in the prompt), ``pending`` (not activated yet), ``retired``
        (Sparky retired the view; never in the prompt) or ``hidden``
        (failed the read-time safety screen), and the ``reason`` when it is not
        active. EVERY active node is ``active``, shown in this turn's prompt or not
        (the prompt picks per turn; ``limit`` / ``view_limit`` are kept for callers
        and no longer hide anything). Active first (in standing order), then pending
        ones by recency, retired, hidden ones last. Read-only."""
        rows = await self.list_self(user_id, decay_rate=decay_rate, session=session)
        shown, over = self._split_by_cap(rows, len(rows), len(rows))
        out: List[Dict[str, Any]] = []
        for r in shown + over:
            out.append({**r, "status": STATUS_ACTIVE, "reason": ""})
        for r in rows:
            if r["active"] or r.get("retired"):
                continue
            if not r["safe"]:
                continue
            out.append({**r, "status": STATUS_PENDING})
        for r in rows:
            if r.get("retired"):
                out.append({**r, "status": STATUS_RETIRED, "reason": ""})
        for r in rows:
            if not r["safe"] and not r.get("retired"):
                out.append({**r, "status": STATUS_HIDDEN, "reason": REASON_SCREEN})
        return out

    async def self_users(self, *, session: Any = None) -> List[str]:
        """Users that hold at least one self node."""
        async with self.session(session) as s:
            rows = await s.execute(
                text(
                    "SELECT DISTINCT user_id FROM kg_nodes "
                    "WHERE namespace = CAST('self' AS kg_namespace) "
                    "AND user_id IS NOT NULL ORDER BY user_id"
                )
            )
            return [str(r[0]) for r in rows]

    async def self_nodes_with_embedding(
        self, user_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """``user_id``'s self nodes, oldest first, with their embedding (the
        duplicate cleanup). Nobody else's."""
        if not user_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        """
                        SELECT id, node_type, label, summary, provenance, created_at,
                               CAST(embedding AS text) AS emb
                        FROM kg_nodes
                        WHERE namespace = CAST('self' AS kg_namespace)
                          AND user_id = :user_id AND embedding IS NOT NULL
                          AND node_type = ANY(:types)
                        ORDER BY created_at, id
                        """
                    ),
                    {"user_id": user_id, "types": list(SELF_NODE_TYPES)},
                )
            ).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            d["embedding"] = [float(x) for x in d.pop("emb").strip("[]").split(",")]
            out.append(d)
        return out

    async def merge_self_pair(
        self,
        keep: Dict[str, Any],
        dup: Dict[str, Any],
        *,
        expect: Optional[Dict[Any, str]] = None,
        session: Any = None,
    ) -> str:
        """Merge the self node ``dup`` into the (older) ``keep`` of the same user and
        type: the evidence threads are unioned (a thread counts once), edges are
        re-pointed, ``keep``'s id survives. The caller holds
        ``lock_scope("self", user_id)``.

        The surviving TEXT is one that is entitled to be active: text the user stated
        beats a reflection's (when both are explicit the newer wins, like at write
        time); otherwise text from a clean sighting beats text seen only in chats
        with outside content; otherwise ``keep``'s. A pair whose merged node would be
        active on text that no clean or explicit sighting backs is left alone.

        ``expect`` maps a node id to its ``self_text_hash`` when the pair was judged;
        a node that changed since is left alone. Returns ``"merged"``, ``"gone"``,
        ``"changed"``, ``"retired"`` (one side retired, the other not) or
        ``"skipped"`` (no safe text)."""
        async with self.session(session) as s:
            fresh = {
                r["id"]: dict(r)
                for r in (
                    await s.execute(
                        text(
                            "SELECT id, user_id, CAST(namespace AS text) AS namespace, "
                            "node_type, label, summary, provenance FROM kg_nodes "
                            "WHERE id = ANY(:ids)"
                        ),
                        {"ids": [keep["id"], dup["id"]]},
                    )
                ).mappings().all()
            }
            if keep["id"] not in fresh or dup["id"] not in fresh:
                return "gone"
            keep, dup = fresh[keep["id"]], fresh[dup["id"]]
            if expect and any(
                self_text_hash(n) != expect.get(n["id"], self_text_hash(n))
                for n in (keep, dup)
            ):
                return "changed"
            if (
                keep["namespace"] != "self"
                or dup["namespace"] != "self"
                or keep["user_id"] != dup["user_id"]
                or keep["node_type"] != dup["node_type"]
            ):
                raise ValueError("self nodes merge only within one user and one type")
            kprov, dprov = dict(keep.get("provenance") or {}), dict(dup.get("provenance") or {})
            if is_retired(kprov) != is_retired(dprov):
                return "retired"  # a retired view never merges with a live one
            ksec, dsec = kprov.get("self") or {}, dprov.get("self") or {}
            k_exp = evidence_summary(kprov)["explicit"]
            d_exp = evidence_summary(dprov)["explicit"]
            k_ok, d_ok = text_is_entitled(ksec), text_is_entitled(dsec)
            if k_exp and d_exp:
                take_dup_text = True  # the user's later correction is not lost
            elif k_exp or d_exp:
                take_dup_text = d_exp
            else:
                take_dup_text = d_ok and not k_ok
            surviving_ok = (
                (d_exp or d_ok) if take_dup_text else (k_exp or k_ok)
            )
            label, summary = (
                (dup.get("label"), dup.get("summary")) if take_dup_text
                else (keep.get("label"), keep.get("summary"))
            )
            merged_self = merge_self_provenance(ksec, dsec, replace_text=take_dup_text)
            if (
                evaluate_gate({"self": merged_self}, keep["node_type"])
                and not surviving_ok
            ):
                return "skipped"
            prov = {k: v for k, v in kprov.items() if k != "self"}
            prov["self"] = merged_self
            known = [dict(x) for x in (prov.get("sources") or [])]
            for src in dprov.get("sources") or []:
                if src not in known:
                    known.append(dict(src))
            if known:
                prov["sources"] = known[-SOURCES_CAP:]
            for url in dprov.get("source_urls") or []:
                if url not in (prov.get("source_urls") or []):
                    prov["source_urls"] = list(prov.get("source_urls") or []) + [url]
            await self._repoint_edges(s, keep["id"], dup["id"])
            await self._normalize_self_links(s, keep["id"])
            await s.execute(
                text(
                    "UPDATE kg_nodes SET label = :label, summary = :summary, "
                    "provenance = CAST(:prov AS jsonb), updated_at = now() WHERE id = :id"
                ),
                {"label": label, "summary": summary, "prov": json.dumps(prov),
                 "id": keep["id"]},
            )
            await s.execute(
                text("DELETE FROM kg_nodes WHERE id = :id"), {"id": dup["id"]}
            )
            return "merged"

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
        self, user_id: str, node_id: uuid.UUID, *, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """Delete one of ``user_id``'s own self nodes (never another user's).
        Returns the deleted row or None."""
        if not user_id:
            return None
        sql = text(
            """
            DELETE FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND user_id = :user_id
              AND id = :id AND node_type = ANY(:types)
            RETURNING id, node_type, label, summary
            """
        )
        async with self.session(session) as s:
            row = (
                (
                    await s.execute(
                        sql,
                        {
                            "id": node_id,
                            "types": list(SELF_NODE_TYPES),
                            "user_id": user_id,
                        },
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def retire_self_node(
        self,
        user_id: str,
        node_id: uuid.UUID,
        reason: Optional[str] = None,
        *,
        max_retired: int = 100,
        session: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Retire one of ``user_id``'s own views: ``provenance['self'].retired =
        {at, reason?}``. The row, its embedding and its evidence stay; it is never
        active until deliberately restated. Only reflection nodes whose text is not
        explicit from a user are retirable. Keeps at most ``max_retired`` retired
        nodes per user (the oldest are deleted). The caller holds
        ``lock_scope("self", user_id)``.

        Returns None (no such node of this user), or ``{"status": "retired" |
        "already" | "not_retirable", "row": {...}, "dropped": n}``."""
        if not user_id:
            return None
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id, node_type, label, summary, provenance FROM kg_nodes "
                        "WHERE namespace = CAST('self' AS kg_namespace) "
                        "AND user_id = :user_id AND id = :id AND node_type = ANY(:types) "
                        "FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": node_id, "types": list(SELF_NODE_TYPES)},
                )
            ).mappings().first()
            if not row:
                return None
            row = dict(row)
            prov = dict(row.get("provenance") or {})
            if is_retired(prov):
                return {"status": "already", "row": row, "dropped": 0}
            if not can_retire(row["node_type"], prov):
                return {"status": "not_retirable", "row": row, "dropped": 0}
            section = dict(prov.get("self") or {})
            entry: Dict[str, Any] = {
                "at": datetime.now(timezone.utc).date().isoformat()
            }
            if reason:
                entry["reason"] = reason
            section["retired"] = entry
            prov["self"] = section
            await s.execute(
                text(
                    "UPDATE kg_nodes SET provenance = CAST(:prov AS jsonb), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"prov": json.dumps(prov), "id": node_id},
            )
            old = (
                await s.execute(
                    text(
                        "SELECT id FROM kg_nodes "
                        "WHERE namespace = CAST('self' AS kg_namespace) "
                        "AND user_id = :user_id "
                        "AND (provenance->'self'->'retired') IS NOT NULL "
                        "ORDER BY provenance->'self'->'retired'->>'at', updated_at, id"
                    ),
                    {"user_id": user_id},
                )
            ).all()
            excess = [r[0] for r in old[: max(0, len(old) - max(1, max_retired))]]
            if excess:
                await s.execute(
                    text("DELETE FROM kg_nodes WHERE id = ANY(:ids)"), {"ids": excess}
                )
            row["provenance"] = prov
            return {"status": "retired", "row": row, "dropped": len(excess)}

    async def delete_self(self, user_id: str, *, session: Any = None) -> int:
        """Delete every self node of ``user_id`` (user deletion). Edges go with
        their nodes by FK cascade; other users' nodes are never touched."""
        if not user_id:
            raise ValueError("delete_self requires a user_id")
        async with self.session(session) as s:
            result = await s.execute(
                text(
                    "DELETE FROM kg_nodes WHERE namespace = CAST('self' AS kg_namespace) "
                    "AND user_id = :user_id"
                ),
                {"user_id": user_id},
            )
            return int(result.rowcount or 0)

    async def link_self_about(
        self,
        user_id: str,
        note_id: uuid.UUID,
        entity_id: uuid.UUID,
        provenance: Dict[str, Any],
        *,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Link one of the user's self views to an entity of the SAME user with an
        ``ABOUT`` edge on the self namespace (reinforced on repeat). Refuses (None)
        unless the note is the user's own self node and the entity is the user's
        own private entity."""
        async with self.session(session) as s:
            ok = (
                await s.execute(
                    text(
                        """
                        SELECT
                          (SELECT count(*) FROM kg_nodes WHERE id = :note
                             AND namespace = CAST('self' AS kg_namespace)
                             AND user_id = :user_id) AS notes,
                          (SELECT count(*) FROM kg_nodes WHERE id = :entity
                             AND namespace = CAST('domain' AS kg_namespace)
                             AND node_type = 'entity' AND user_id = :user_id) AS ents
                        """
                    ),
                    {"note": note_id, "entity": entity_id, "user_id": user_id},
                )
            ).first()
            if not ok or not ok[0] or not ok[1]:
                return {"created": False, "refused": True}
            return await self.upsert_edge(
                note_id, entity_id, "self", ABOUT_RELATION, provenance, session=s
            )

    async def link_self_views(
        self,
        user_id: str,
        a_id: uuid.UUID,
        b_id: uuid.UUID,
        relation: str,
        provenance: Dict[str, Any],
        *,
        max_links: int,
        session: Any = None,
    ) -> Dict[str, Any]:
        """Write one typed link between two of ``user_id``'s own self nodes (the
        caller holds ``lock_scope("self", user_id)`` and has checked that both are
        active). A symmetric relation is stored once, ids in canonical order. Linking
        the same pair and relation again replaces the provenance (note, date) instead
        of adding a row. Returns ``{"status": "created" | "updated" | "missing" |
        "same" | "full"}``."""
        if relation not in SELF_LINK_RELATIONS:
            raise ValueError(f"unknown self link relation: {relation}")
        if a_id == b_id:
            return {"status": "same"}
        src, dst = canonical_link_ends(a_id, b_id, relation)
        async with self.session(session) as s:
            own = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM kg_nodes WHERE id = ANY(:ids) "
                        "AND namespace = CAST('self' AS kg_namespace) AND user_id = :u"
                    ),
                    {"ids": [src, dst], "u": user_id},
                )
            ).scalar()
            if own != 2:
                return {"status": "missing"}
            existing = (
                await s.execute(
                    text(
                        "SELECT id FROM kg_edges WHERE source_id = :s AND target_id = :t "
                        "AND relation = :r"
                    ),
                    {"s": src, "t": dst, "r": relation},
                )
            ).first()
            if existing is None:
                total = (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM kg_edges e "
                            "JOIN kg_nodes a ON a.id = e.source_id "
                            "WHERE e.namespace = CAST('self' AS kg_namespace) "
                            "AND e.relation = ANY(:rels) AND a.user_id = :u"
                        ),
                        {"rels": list(SELF_LINK_RELATIONS), "u": user_id},
                    )
                ).scalar()
                if int(total or 0) >= max_links:
                    return {"status": "full"}
                await s.execute(
                    text(
                        "INSERT INTO kg_edges (source_id, target_id, namespace, relation, "
                        "provenance) VALUES (:s, :t, CAST('self' AS kg_namespace), :r, "
                        "CAST(:prov AS jsonb))"
                    ),
                    {"s": src, "t": dst, "r": relation, "prov": json.dumps(provenance)},
                )
                return {"status": "created"}
            await s.execute(
                text(
                    "UPDATE kg_edges SET provenance = CAST(:prov AS jsonb), "
                    "last_reinforced_at = now() WHERE id = :id"
                ),
                {"prov": json.dumps(provenance), "id": existing[0]},
            )
            return {"status": "updated"}

    async def unlink_self_views(
        self,
        user_id: str,
        a_id: uuid.UUID,
        b_id: uuid.UUID,
        *,
        relation: Optional[str] = None,
        session: Any = None,
    ) -> int:
        """Delete the links between two of ``user_id``'s own self nodes (either
        direction): all of them, or only those of ``relation``. Returns how many
        were removed."""
        rels = [relation] if relation in SELF_LINK_RELATIONS else list(SELF_LINK_RELATIONS)
        async with self.session(session) as s:
            res = await s.execute(
                text(
                    "DELETE FROM kg_edges e USING kg_nodes a, kg_nodes b "
                    "WHERE a.id = e.source_id AND b.id = e.target_id "
                    "AND e.namespace = CAST('self' AS kg_namespace) "
                    "AND e.relation = ANY(:rels) AND a.user_id = :u AND b.user_id = :u "
                    "AND ((e.source_id = :a AND e.target_id = :b) "
                    "  OR (e.source_id = :b AND e.target_id = :a))"
                ),
                {"rels": rels, "u": user_id, "a": a_id, "b": b_id},
            )
            return int(res.rowcount or 0)

    async def self_links(
        self, user_id: str, *, session: Any = None
    ) -> List[Dict[str, Any]]:
        """Every link between two of ``user_id``'s own self nodes (any status; use
        ``self_model.live_links`` to keep those between active views). The note is
        screened again here: one that fails the screen is returned empty."""
        if not user_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT e.id, e.source_id, e.target_id, e.relation, e.provenance, "
                        "e.last_reinforced_at FROM kg_edges e "
                        "JOIN kg_nodes a ON a.id = e.source_id "
                        "JOIN kg_nodes b ON b.id = e.target_id "
                        "WHERE e.namespace = CAST('self' AS kg_namespace) "
                        "AND e.relation = ANY(:rels) AND a.user_id = :u AND b.user_id = :u "
                        "AND a.namespace = CAST('self' AS kg_namespace) "
                        "AND b.namespace = CAST('self' AS kg_namespace) "
                        "ORDER BY e.created_at, e.id"
                    ),
                    {"rels": list(SELF_LINK_RELATIONS), "u": user_id},
                )
            ).mappings().all()
        out = []
        for r in rows:
            prov = r["provenance"] or {}
            note = " ".join(str(prov.get("note") or "").split())
            if note and not is_safe_note_text(note):
                note = ""
            at = prov.get("at")
            out.append(
                {
                    "id": r["id"], "source_id": r["source_id"], "target_id": r["target_id"],
                    "relation": r["relation"], "note": note[:MAX_LINK_NOTE_CHARS] or None,
                    "by": prov.get("by"),
                    "at": at or (
                        r["last_reinforced_at"].isoformat()
                        if hasattr(r["last_reinforced_at"], "isoformat") else None
                    ),
                }
            )
        return out

    @staticmethod
    async def _normalize_self_links(session: Any, node_id: uuid.UUID) -> None:
        """After edges were re-pointed onto ``node_id``: put the ends of every
        symmetric self link of it back in canonical order, dropping a row whose
        mirror already exists."""
        rows = (
            await session.execute(
                text(
                    "SELECT id, source_id, target_id, relation FROM kg_edges "
                    "WHERE namespace = CAST('self' AS kg_namespace) "
                    "AND relation = ANY(:rels) AND (source_id = :n OR target_id = :n)"
                ),
                {"rels": list(SYMMETRIC_LINK_RELATIONS), "n": node_id},
            )
        ).mappings().all()
        for e in rows:
            if str(e["source_id"]) <= str(e["target_id"]):
                continue
            mirror = (
                await session.execute(
                    text(
                        "SELECT id FROM kg_edges WHERE source_id = :s AND target_id = :t "
                        "AND relation = :r"
                    ),
                    {"s": e["target_id"], "t": e["source_id"], "r": e["relation"]},
                )
            ).first()
            if mirror is not None:
                await session.execute(
                    text("DELETE FROM kg_edges WHERE id = :id"), {"id": e["id"]}
                )
            else:
                await session.execute(
                    text(
                        "UPDATE kg_edges SET source_id = :s, target_id = :t WHERE id = :id"
                    ),
                    {"s": e["target_id"], "t": e["source_id"], "id": e["id"]},
                )

    async def find_self(
        self,
        user_id: str,
        *,
        node_id: Optional[uuid.UUID] = None,
        id_prefix: Optional[str] = None,
        embedding: Optional[Sequence[float]] = None,
        query: Optional[str] = None,
        k: int = 5,
        min_similarity: float = 0.6,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """``user_id``'s own self nodes by id, by id prefix (hex digits, dashes
        ignored), or matching ``query`` by meaning or by words (all of them, active,
        pending or retired: for removing and showing what is stored). Another user's
        nodes are never found."""
        if not user_id:
            return []
        params: Dict[str, Any] = {
            "types": list(SELF_NODE_TYPES),
            "k": max(1, k),
            "user_id": user_id,
        }
        select = "SELECT id, node_type, label, summary, provenance, updated_at"
        base = """
            FROM kg_nodes
            WHERE namespace = CAST('self' AS kg_namespace)
              AND user_id = :user_id AND node_type = ANY(:types)
        """
        if node_id is not None:
            params["id"] = node_id
            sql = text(select + base + " AND id = :id")
        elif id_prefix is not None:
            hexs = (id_prefix or "").strip().lower().replace("-", "")
            if not hexs or any(c not in "0123456789abcdef" for c in hexs):
                return []
            params["prefix"] = hexs + "%"
            params["k"] = 10
            sql = text(
                select + base
                + " AND replace(CAST(id AS text), '-', '') LIKE :prefix "
                "ORDER BY id LIMIT :k"
            )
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
        user_id: str,
        embedding: Sequence[float],
        *,
        k: int = 5,
        min_similarity: float = 0.5,
        session: Any = None,
    ) -> List[Dict[str, Any]]:
        """``user_id``'s self nodes close to ``embedding`` with their ``active`` /
        evidence fields (pending ones included, so the caller can label them)."""
        found = await self.find_self(
            user_id, embedding=embedding, k=k, min_similarity=min_similarity,
            session=session,
        )
        if not found:
            return []
        by_id = {r["id"]: r for r in await self.list_self(user_id, session=session)}
        out = []
        for row in found:
            full = by_id.get(row["id"])
            if full and not full.get("retired"):
                out.append({**full, "similarity": row.get("similarity")})
        return out

    # -- the blind "outside view" (kg_outside_view_runs / kg_outside_view_items) ----
    # Separate tables on purpose: no self-model reader looks at them, and nothing
    # here touches kg_nodes or kg_edges.

    async def replace_outside_view(
        self,
        user_id: str,
        *,
        chat_ids: Sequence[str],
        model: str,
        dropped: Dict[str, int],
        items: Sequence[Dict[str, Any]],
        keep_runs: int = 2,
        session: Any = None,
    ) -> str:
        """Store a new run for ``user_id`` and prune that user's older runs, keeping the
        newest ``keep_runs`` (this one and one earlier, for comparison). Only that
        user's rows are ever touched. Returns the run id."""
        if not user_id:
            raise ValueError("outside view needs a user")
        run_id = uuid.uuid4()
        async with self.session(session) as s:
            await s.execute(
                text(
                    "INSERT INTO kg_outside_view_runs "
                    "(id, user_id, chat_count, chat_ids, model, dropped) "
                    "VALUES (:id, :u, :n, CAST(:ids AS jsonb), :m, CAST(:d AS jsonb))"
                ),
                {
                    "id": run_id, "u": user_id, "n": len(chat_ids),
                    "ids": json.dumps(list(chat_ids)), "m": model or "",
                    "d": json.dumps(dropped or {}),
                },
            )
            for position, item in enumerate(items):
                await s.execute(
                    text(
                        "INSERT INTO kg_outside_view_items "
                        "(id, run_id, position, statement, kind, chats, quote) "
                        "VALUES (:id, :r, :p, :s, :k, CAST(:c AS jsonb), :q)"
                    ),
                    {
                        "id": uuid.uuid4(), "r": run_id, "p": position,
                        "s": item["statement"], "k": item["kind"],
                        "c": json.dumps(list(item["chats"])), "q": item.get("quote") or "",
                    },
                )
            await s.execute(
                text(
                    "DELETE FROM kg_outside_view_runs WHERE user_id = :u AND id NOT IN ("
                    "SELECT id FROM kg_outside_view_runs WHERE user_id = :u "
                    "ORDER BY created_at DESC, id LIMIT :keep)"
                ),
                {"u": user_id, "keep": max(int(keep_runs), 1)},
            )
        return str(run_id)

    async def get_outside_view(
        self, user_id: str, *, previous: bool = False, session: Any = None
    ) -> Optional[Dict[str, Any]]:
        """``user_id``'s newest run (or the one before it with ``previous``) with its
        observations in order: ``{id, created_at, chat_count, model, dropped,
        items: [{statement, kind, chats, quote}]}``. Nobody else's."""
        if not user_id:
            return None
        async with self.session(session) as s:
            run = (
                await s.execute(
                    text(
                        "SELECT id, created_at, chat_count, model, dropped "
                        "FROM kg_outside_view_runs WHERE user_id = :u "
                        "ORDER BY created_at DESC, id OFFSET :o LIMIT 1"
                    ),
                    {"u": user_id, "o": 1 if previous else 0},
                )
            ).mappings().first()
            if run is None:
                return None
            rows = (
                await s.execute(
                    text(
                        "SELECT statement, kind, chats, quote FROM kg_outside_view_items "
                        "WHERE run_id = :r ORDER BY position"
                    ),
                    {"r": run["id"]},
                )
            ).mappings().all()
        return {
            "id": str(run["id"]),
            "created_at": run["created_at"],
            "chat_count": int(run["chat_count"]),
            "model": run["model"],
            "dropped": dict(run["dropped"] or {}),
            "items": [dict(r) for r in rows],
        }

    async def outside_view_counts(self, user_id: str, *, session: Any = None) -> Dict[str, int]:
        """``{runs, items}`` stored for ``user_id`` (ids and counts only)."""
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT count(DISTINCT r.id) AS runs, count(i.id) AS items "
                        "FROM kg_outside_view_runs r LEFT JOIN kg_outside_view_items i "
                        "ON i.run_id = r.id WHERE r.user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).mappings().one()
        return {"runs": int(row["runs"]), "items": int(row["items"])}

    # -- the per-turn grounding record (turn_grounding) -------------------------------
    # One small table the runtime writes; nothing here touches kg_nodes or kg_edges.

    async def add_turn_grounding(
        self,
        *,
        user_id: str,
        chat_id: str,
        turn_kind: str,
        turn_index: int,
        record: Dict[str, Any],
        keep_rows: int,
        session: Any = None,
    ) -> str:
        """Store one turn's row for ``user_id`` and drop that user's oldest rows beyond
        ``keep_rows``. ``record`` is ``sparky.grounding.build_record``'s result."""
        if not user_id or not chat_id:
            raise ValueError("a grounding row needs a user and a chat")
        counts = record.get("counts") or {}
        # A record without the three ``tool_*`` counts (the single legacy ``tool``) stores NULL
        # for the split: "not recorded", never a 0 that claims nothing was read.
        split = not counts.get("tool")
        tool_read, tool_search, tool_other = (
            (int(counts.get(k, 0)) for k in ("tool_read", "tool_search", "tool_other"))
            if split else (None, None, None)
        )
        row_id = uuid.uuid4()
        async with self.session(session) as s:
            await s.execute(
                text(
                    "INSERT INTO turn_grounding (id, user_id, chat_id, turn_index, turn_kind, "
                    "local_turn, clean_chat, partial, tool_calls, identifiers, n_tool, n_user, n_earlier, "
                    "n_prompt, n_none, n_tool_read, n_tool_search, n_tool_other, delegate_chat, items) "
                    "VALUES (:id, :u, :c, :ti, :k, :lt, :cc, :pa, :tc, :n, "
                    ":a, :b, :d, :e, :f, :tr, :ts, :to, :dc, CAST(:items AS jsonb))"
                ),
                {
                    "id": row_id, "u": user_id, "c": chat_id, "ti": int(turn_index),
                    "k": (turn_kind or "")[:64], "lt": bool(record.get("local_turn")),
                    "cc": record.get("clean_chat") is True, "pa": record.get("partial") is True,
                    "tc": int(record.get("tool_calls") or 0),
                    "n": int(record.get("identifiers") or 0),
                    "a": int(counts.get("tool", 0)) + (tool_read + tool_search + tool_other if split else 0),
                    "tr": tool_read, "ts": tool_search, "to": tool_other,
                    "dc": record.get("delegate_chat") is True,
                    "b": int(counts.get("user", 0)),
                    "d": int(counts.get("earlier", 0)), "e": int(counts.get("prompt", 0)),
                    "f": int(counts.get("none", 0)),
                    "items": json.dumps(list(record.get("items") or [])),
                },
            )
            await s.execute(
                text(
                    "DELETE FROM turn_grounding WHERE user_id = :u AND id NOT IN ("
                    "SELECT id FROM turn_grounding WHERE user_id = :u "
                    "ORDER BY created_at DESC, id LIMIT :keep)"
                ),
                {"u": user_id, "keep": max(int(keep_rows), 1)},
            )
        return str(row_id)

    async def grounding_aggregate(
        self, user_id: str, since: Any, *, exclude_delegate: bool = False, session: Any = None
    ) -> Dict[str, int]:
        """Counts over ``user_id``'s rows created at or after ``since`` (nobody else's). Rows of a
        resumed approval turn (``partial``: only part of the turn was seen) are left out of every
        count and reported as ``partial_turns``. ``exclude_delegate`` leaves out rows of delegate
        chats. ``n_tool_read/search/other`` sum only rows that recorded the split; ``n_tool_unsplit``
        is the ``n_tool`` of the older rows that did not."""
        if not user_id:
            return {}
        delegate_sql = " AND NOT delegate_chat" if exclude_delegate else ""
        async with self.session(session) as s:
            partial = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM turn_grounding "
                        "WHERE user_id = :u AND created_at >= :since AND partial"
                    ),
                    {"u": user_id, "since": since},
                )
            ).scalar_one()
            row = (
                await s.execute(
                    text(
                        "SELECT count(*) AS turns, "
                        "count(*) FILTER (WHERE identifiers > 0) AS turns_with_identifiers, "
                        "COALESCE(sum(identifiers), 0) AS identifiers, "
                        "COALESCE(sum(n_tool), 0) AS n_tool, COALESCE(sum(n_user), 0) AS n_user, "
                        "COALESCE(sum(n_earlier), 0) AS n_earlier, COALESCE(sum(n_prompt), 0) AS n_prompt, "
                        "COALESCE(sum(n_none), 0) AS n_none, "
                        "COALESCE(sum(n_tool_read), 0) AS n_tool_read, "
                        "COALESCE(sum(n_tool_search), 0) AS n_tool_search, "
                        "COALESCE(sum(n_tool_other), 0) AS n_tool_other, "
                        "COALESCE(sum(n_tool) FILTER (WHERE n_tool_read IS NULL), 0) AS n_tool_unsplit, "
                        "count(*) FILTER (WHERE tool_calls = 0) AS turns_no_tools, "
                        "COALESCE(sum(identifiers) FILTER (WHERE tool_calls = 0), 0) AS ids_no_tools, "
                        "COALESCE(sum(n_none) FILTER (WHERE tool_calls = 0), 0) AS none_no_tools, "
                        "count(*) FILTER (WHERE tool_calls > 0) AS turns_tools, "
                        "COALESCE(sum(identifiers) FILTER (WHERE tool_calls > 0), 0) AS ids_tools, "
                        "COALESCE(sum(n_none) FILTER (WHERE tool_calls > 0), 0) AS none_tools "
                        "FROM turn_grounding WHERE user_id = :u AND created_at >= :since AND NOT partial"
                        + delegate_sql
                    ),
                    {"u": user_id, "since": since},
                )
            ).mappings().one()
        out = {k: int(v or 0) for k, v in dict(row).items()}
        out["partial_turns"] = int(partial or 0)
        return out

    async def grounding_recent_none(
        self, user_id: str, since: Any, *, limit: int = 40, session: Any = None
    ) -> List[Dict[str, Any]]:
        """``user_id``'s newest rows (since ``since``) with at least one ungrounded identifier:
        ``{chat_id, created_at, local_turn, clean_chat, items}`` (resumed, partial turns excluded)."""
        if not user_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT chat_id, created_at, local_turn, clean_chat, items FROM turn_grounding "
                        "WHERE user_id = :u AND created_at >= :since AND n_none > 0 AND NOT partial "
                        "ORDER BY created_at DESC, id LIMIT :lim"
                    ),
                    {"u": user_id, "since": since, "lim": max(int(limit), 1)},
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def grounding_recent_turns(
        self, user_id: str, since: Any, *, limit: int = 5, session: Any = None
    ) -> List[Dict[str, Any]]:
        """``user_id``'s newest rows (since ``since``, nobody else's) with at least one identifier:
        ``{created_at, clean_chat, items}`` (resumed, partial turns excluded)."""
        if not user_id:
            return []
        async with self.session(session) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT created_at, clean_chat, items FROM turn_grounding "
                        "WHERE user_id = :u AND created_at >= :since AND identifiers > 0 AND NOT partial "
                        "ORDER BY created_at DESC, id LIMIT :lim"
                    ),
                    {"u": user_id, "since": since, "lim": max(int(limit), 1)},
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    async def grounding_kind_counts(
        self, user_id: str, since: Any, *, session: Any = None
    ) -> Dict[str, Any]:
        """Per identifier kind and class, over ``user_id``'s rows since ``since`` (resumed, partial
        turns excluded): ``{"cells": [{kind, class, n}], "turns_without_items": N}``. Numbers and
        kind/class names only: no identifier text is selected. ``turns_without_items`` counts rows
        that have identifiers but no per-item list (older rows)."""
        if not user_id:
            return {"cells": [], "turns_without_items": 0}
        async with self.session(session) as s:
            cells = (
                await s.execute(
                    text(
                        "SELECT i->>'kind' AS kind, i->>'class' AS class, count(*) AS n "
                        "FROM turn_grounding t, jsonb_array_elements(t.items) i "
                        "WHERE t.user_id = :u AND t.created_at >= :since AND NOT t.partial "
                        "GROUP BY 1, 2"
                    ),
                    {"u": user_id, "since": since},
                )
            ).mappings().all()
            missing = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM turn_grounding WHERE user_id = :u AND created_at >= :since "
                        "AND NOT partial AND identifiers > 0 AND jsonb_array_length(items) = 0"
                    ),
                    {"u": user_id, "since": since},
                )
            ).scalar_one()
        return {
            "cells": [
                {"kind": str(r["kind"] or ""), "class": str(r["class"] or ""), "n": int(r["n"])}
                for r in cells
            ],
            "turns_without_items": int(missing or 0),
        }

    async def grounding_last_counts(
        self, user_id: str, chat_id: str, *, session: Any = None
    ) -> Optional[Dict[str, int]]:
        """Counts ``{read, search, none}`` of the newest finished (not partial) turn of this chat
        and this user that has at least one identifier; None when there is none or the row did
        not record the read/search split. Numbers only: no identifier text is selected."""
        if not user_id or not chat_id:
            return None
        base = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT n_tool_read, n_tool_search, n_none FROM turn_grounding "
                        "WHERE chat_id = :c AND user_id = :u AND identifiers > 0 AND NOT partial "
                        "ORDER BY created_at DESC, id LIMIT 1"
                    ),
                    {"c": base, "u": user_id},
                )
            ).mappings().first()
        if row is None or row["n_tool_read"] is None or row["n_tool_search"] is None:
            return None
        return {
            "read": int(row["n_tool_read"]),
            "search": int(row["n_tool_search"]),
            "none": int(row["n_none"] or 0),
        }

    async def delete_grounding_for_chat(self, chat_id: str, *, session: Any = None) -> int:
        """Delete every grounding row of this chat (its task threads count as the chat)."""
        if not chat_id:
            return 0
        base = str(chat_id).split(":task:", 1)[0]
        async with self.session(session) as s:
            result = await s.execute(
                text("DELETE FROM turn_grounding WHERE chat_id = :c"), {"c": base}
            )
            return int(result.rowcount or 0)

    async def delete_grounding_for_user(self, user_id: str, *, session: Any = None) -> int:
        """Delete every grounding row of ``user_id`` (user deletion)."""
        if not user_id:
            raise ValueError("delete_grounding_for_user requires a user_id")
        async with self.session(session) as s:
            result = await s.execute(
                text("DELETE FROM turn_grounding WHERE user_id = :u"), {"u": user_id}
            )
            return int(result.rowcount or 0)
