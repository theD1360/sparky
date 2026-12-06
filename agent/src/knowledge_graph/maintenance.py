"""One-off maintenance of the knowledge graph (run through ``sparky db ...``)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from knowledge_graph.schema import subject_key_of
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


# -- same-claim cleanup of existing notes ----------------------------------------------


def _cosine(a: List[float], b: List[float]) -> float:
    import math

    if len(a) != len(b) or not a:
        return 0.0
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


async def merge_duplicates(
    store: KGStore,
    user_id: str,
    *,
    dry_run: bool = False,
    judge: Optional[Any] = None,
    compiler: Optional[Any] = None,
    apply_summaries: bool = False,
) -> Dict[str, Any]:
    """Apply the insert-time duplicate rules to a user's EXISTING data.

    1. exact-label persona duplicates (``merge_persona_duplicates``);
    2. duplicate entities (same key, or one's name an alias of the other);
    3. same-claim merge: a note is merged into an OLDER one of the same scope
       when they share the subject (persona) or an entity (domain), their types
       are compatible (``claims.type_family``), cosine >= the same-claim
       threshold and the judge (one batched question per candidate set) says
       "same claim"; a private domain note also merges without the judge at
       cosine >= 0.80 with high label overlap (the insert-time rule) and any
       same-type pair at >= 0.88. A failing judge never merges.

    4. repeated summaries are only REPORTED (``summaries_cleaned`` counts them) unless
       ``apply_summaries`` is set (CLI ``--apply``).

    Idempotent. With ``dry_run`` nothing is written and no cache is touched.
    Returns ``{"exact": report, "entities": [...], "claims": [...], "removed": n}``.
    """
    from knowledge_graph import claims
    from knowledge_graph.entities import default_claim_judge

    repaired = await repair_first_name_aliases(store, user_id, dry_run=dry_run)
    exact = await store.merge_persona_duplicates(user_id, dry_run=dry_run)
    ent_report = await merge_duplicate_entities(store, user_id, dry_run=dry_run)
    judge = judge or default_claim_judge
    report: Dict[str, Any] = {
        "exact": exact,
        "entities": ent_report,
        "claims": [],
        "removed": exact["removed"] + sum(len(e["removed"]) for e in ent_report),
        "judge_errors": 0,
        "first_name_aliases_removed": repaired,
        "summaries_cleaned": 0,
    }
    threshold = claims.same_claim_threshold()
    low = claims.private_note_merge_threshold()
    notes = await store.cleanup_notes(user_id)
    gone: set = set()
    async with store.session() as s:
        if not dry_run:
            await store.lock_scope("domain", user_id, private=True, session=s)
            await store.lock_scope("persona", user_id, session=s)
        about: Dict[Any, set] = {}
        rows = (
            await s.execute(
                text(
                    "SELECT source_id, target_id FROM kg_edges "
                    "WHERE relation = 'ABOUT' AND source_id = ANY(:ids)"
                ),
                {"ids": [n["id"] for n in notes]},
            )
        ).all()
        for src, dst in rows:
            about.setdefault(src, set()).add(dst)
        for i, note in enumerate(notes):
            if note["id"] in gone:
                continue
            ns = note["namespace"]
            subj = subject_key_of(note["provenance"])
            fam = claims.type_family(ns, note["node_type"])
            pool = []
            for older in notes[:i]:
                if older["id"] in gone or older["namespace"] != ns:
                    continue
                if older["node_type"] not in fam:
                    continue
                sim = _cosine(note["embedding"], older["embedding"])
                if ns == "persona":
                    osubj = subject_key_of(older["provenance"])
                    shared = bool(
                        subj and osubj
                        and about.get(note["id"], set()) & about.get(older["id"], set())
                    )
                    if osubj != subj and not shared:
                        continue
                    linked = True
                else:
                    linked = bool(about.get(note["id"], set()) & about.get(older["id"], set()))
                auto = older["node_type"] == note["node_type"] and sim >= 0.88
                close_private = (
                    ns == "domain" and sim >= low
                    and claims.label_overlap(note["label"], older["label"])
                    >= claims.label_overlap_min()
                )
                # Only the plain 0.88 same-type rule merges without the judge;
                # everything else, close private notes included, is judged.
                if (linked and sim >= threshold) or auto or close_private:
                    pool.append((older, sim, auto))
            if not pool:
                continue
            pool.sort(key=lambda t: -t[1])
            target = None
            auto_hit = next((p for p in pool if p[2]), None)
            if auto_hit:
                target = auto_hit[0]
            else:
                try:
                    flags = await judge(
                        {"label": note["label"], "summary": note["summary"] or ""},
                        [{"label": p[0]["label"], "summary": p[0]["summary"] or ""}
                         for p in pool],
                    )
                except Exception:
                    report["judge_errors"] += 1
                    continue  # never merge on error
                for (older, _sim, _auto), yes in zip(pool, list(flags)):
                    if yes is True:
                        target = older
                        break
            if target is None:
                continue
            entry = {
                "namespace": ns,
                "kept": str(target["id"]),
                "kept_label": target["label"],
                "removed": str(note["id"]),
                "removed_label": note["label"],
            }
            report["claims"].append(entry)
            report["removed"] += 1
            gone.add(note["id"])
            if not dry_run:
                await store.merge_claim_pair(target, note, session=s)
                about.setdefault(target["id"], set()).update(
                    about.get(note["id"], set())
                )
    # Earlier merges appended every rephrasing of a claim to the note's summary: keep
    # the fullest wording of each claim (see ``knowledge_graph.summaries``).
    report["summaries_cleaned"] = await clean_note_summaries(
        store, user_id,
        [n for n in await store.cleanup_notes(user_id) if n["id"] not in gone],
        dry_run=dry_run or not apply_summaries,
    )
    if (report["removed"] or (report["summaries_cleaned"] and apply_summaries)) and not dry_run:
        if compiler is None:
            from knowledge_graph.compiler import GraphCompiler

            compiler = GraphCompiler(store)
        await compiler.persona_changed(user_id)
        from events.resource_events import flush_resource_events

        await flush_resource_events()
    return report


async def clean_note_summaries(
    store: KGStore, user_id: str, notes: List[Dict[str, Any]], *, dry_run: bool = True
) -> int:
    """Rewrite the summaries of ``notes`` that repeat themselves; returns how many were
    (or, by default, only would be) rewritten. Dry run unless told otherwise."""
    from knowledge_graph.summaries import clean_summary

    todo = []
    for n in notes:
        old = n.get("summary") or ""
        new = clean_summary(old)
        if new != old:
            todo.append((n["id"], new))
    if todo and not dry_run:
        async with store.session() as s:
            for node_id, summary in todo:
                await s.execute(
                    text(
                        "UPDATE kg_nodes SET summary = :summary, updated_at = now() "
                        "WHERE id = :id AND user_id = :user_id"
                    ),
                    {"summary": summary, "id": node_id, "user_id": user_id},
                )
    return len(todo)


async def remove_empty_legacy_nodes(
    store: KGStore, *, dry_run: bool = False
) -> List[Dict[str, Any]]:
    """Delete shared nodes that migration 010 copied from the old graph with no text:
    a ``concept`` / ``fact`` with a blank summary, no embedding-bearing content, no edge
    of any kind and no recorded sources (nothing links to them and nothing was learned
    from them). Their description, if any, only lives in ``provenance.legacy_properties``.
    Anything with an edge or evidence is kept. Returns the nodes removed (or found)."""
    where = """
        n.namespace = CAST('domain' AS kg_namespace)
          AND n.user_id IS NULL
          AND n.node_type IN ('concept', 'fact')
          AND COALESCE(BTRIM(n.summary), '') = ''
          AND n.provenance ? 'legacy_node_id'
          AND COALESCE(jsonb_array_length(
                CASE WHEN jsonb_typeof(n.provenance->'sources') = 'array'
                     THEN n.provenance->'sources' ELSE '[]'::jsonb END), 0) = 0
          AND NOT EXISTS (SELECT 1 FROM kg_edges e
                          WHERE e.source_id = n.id OR e.target_id = n.id)
    """
    async with store.session() as s:
        if dry_run:
            sql = text(
                "SELECT n.id, n.node_type, n.label, n.provenance->>'legacy_node_id' AS legacy_id "
                f"FROM kg_nodes n WHERE {where} ORDER BY n.created_at, n.id"
            )
        else:
            # The whole predicate again in the DELETE: an edge or source added since
            # a listing keeps its node.
            sql = text(
                f"DELETE FROM kg_nodes n WHERE {where} "
                "RETURNING n.id, n.node_type, n.label, n.provenance->>'legacy_node_id' AS legacy_id"
            )
        return [dict(r) for r in (await s.execute(sql)).mappings().all()]


async def merge_duplicate_entities(
    store: KGStore, user_id: str, *, dry_run: bool = False
) -> List[Dict[str, Any]]:
    """Merge a user's private entities that share a key or alias key (union
    find): oldest kept, aliases unioned, edges re-pointed."""
    from knowledge_graph.entities import entity_info

    entities = await store.list_entities(user_id=user_id, private=True)
    parent: Dict[Any, Any] = {e["id"]: e["id"] for e in entities}

    def find(x: Any) -> Any:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    owner_of: Dict[str, Any] = {}
    for e in entities:
        info = entity_info(e)
        parts = info["key"].split()
        # Merge only on the full canonical key or an explicitly stored FULL alias:
        # never on a first name ("priya" is shared by Priya Raman and Priya Shah).
        safe_aliases = [
            k for k in info["alias_keys"]
            if not (info["kind"] == "person" and len(parts) > 1 and k == parts[0])
        ]
        for k in {info["key"], *safe_aliases}:
            if k in owner_of:
                parent[find(e["id"])] = find(owner_of[k])
            else:
                owner_of[k] = e["id"]
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for e in entities:
        groups.setdefault(find(e["id"]), []).append(e)
    report: List[Dict[str, Any]] = []
    async with store.session() as s:
        if not dry_run:
            await store.lock_scope("domain", user_id, private=True, session=s)
        for members in groups.values():
            if len(members) < 2:
                continue
            keep, dups = members[0], members[1:]
            report.append(
                {
                    "label": keep["label"],
                    "kept": str(keep["id"]),
                    "removed": [str(d["id"]) for d in dups],
                }
            )
            if not dry_run:
                await store.merge_entities(keep, dups, session=s)
    return report


async def repair_first_name_aliases(
    store: KGStore, user_id: str, *, dry_run: bool = False
) -> int:
    """Remove first-name aliases ("priya" on "Priya Raman") stored by an earlier
    version: they made a different person with that first name resolve to this
    entity. Returns how many aliases were (or would be) removed."""
    from knowledge_graph.entities import entity_info
    from knowledge_graph.schema import entity_key

    removed = 0
    async with store.session() as s:
        for e in await store.list_entities(
            user_id=user_id, private=True, kind="person", session=s
        ):
            info = entity_info(e)
            parts = info["key"].split()
            if len(parts) < 2 or parts[0] not in info["alias_keys"]:
                continue
            removed += 1
            if dry_run:
                continue
            prov = dict(e["provenance"] or {})
            ent = dict(prov.get("entity") or {})
            ent["alias_keys"] = [k for k in info["alias_keys"] if k != parts[0]]
            ent["aliases"] = [a for a in info["aliases"] if entity_key(a) != parts[0]]
            ent["alias_sources"] = {
                k: v for k, v in (ent.get("alias_sources") or {}).items() if k != parts[0]
            }
            prov["entity"] = ent
            await store.update_entity(e["id"], provenance=prov, session=s)
    return removed


# -- near-duplicate self nodes ------------------------------------------------------


async def merge_self_duplicates(
    store: KGStore,
    user_id: Optional[str] = None,
    *,
    dry_run: bool = True,
    judge: Optional[Any] = None,
    compiler: Optional[Any] = None,
) -> Dict[str, Any]:
    """Merge a user's near-duplicate self nodes (same user, same kind) into the OLDEST
    of each group: evidence threads unioned, edges re-pointed, text the user stated
    kept over a reflection's. All users with self nodes when ``user_id`` is None.

    Two nodes are a pair when their wordings agree on negation, numbers and contrary
    words (``same_view_guard``) and their cosine is at least the write-time threshold
    (``self_dup_threshold``), or at least ``SELF_DUP_JUDGE_FLOOR`` AND the same-claim
    judge says "same claim" (a failing judge never merges). Idempotent; dry-run by
    default (nothing written, no cache touched). The report holds counts and ids only.
    """
    from knowledge_graph.entities import default_claim_judge
    from knowledge_graph.self_model import (
        SELF_DUP_JUDGE_FLOOR,
        is_retired,
        same_view_guard,
        self_dup_threshold,
        self_text_hash,
    )

    judge = judge or default_claim_judge
    threshold = self_dup_threshold()
    users = [user_id] if user_id else await store.self_users()
    report: Dict[str, Any] = {
        "users": len(users), "merged": 0, "judge_errors": 0, "judged": 0,
        "skipped": 0, "pairs": [], "skipped_pairs": [],
    }
    changed: List[str] = []
    for uid in users:
        # Phase 1, no lock: find the pairs and ask the judge (slow model calls).
        async with store.session() as s:
            nodes = await store.self_nodes_with_embedding(uid, session=s)
        plan: List[tuple] = []
        gone: set = set()
        for i, node in enumerate(nodes):
            if node["id"] in gone:
                continue
            mine = " ".join(x for x in (node["label"], node["summary"]) if x)
            pool = []
            for older in nodes[:i]:
                if older["id"] in gone or older["node_type"] != node["node_type"]:
                    continue
                sim = _cosine(node["embedding"], older["embedding"])
                if sim < SELF_DUP_JUDGE_FLOOR:
                    continue
                theirs = " ".join(x for x in (older["label"], older["summary"]) if x)
                if not same_view_guard(mine, theirs):
                    continue
                if is_retired(node.get("provenance")) != is_retired(older.get("provenance")):
                    # a retired view never merges with a live one
                    report["skipped_pairs"].append(
                        {"user": uid, "node_type": node["node_type"],
                         "kept": str(older["id"]), "removed": str(node["id"]),
                         "reason": "retired"}
                    )
                    report["skipped"] += 1
                    continue
                pool.append((older, sim))
            if not pool:
                continue
            certain = [p for p in pool if p[1] > threshold]
            target = None
            if certain:
                target = certain[0][0]  # the oldest
            else:
                report["judged"] += 1
                try:
                    flags = await judge(
                        {"label": node["label"], "summary": node["summary"] or ""},
                        [{"label": p[0]["label"], "summary": p[0]["summary"] or ""}
                         for p in pool],
                    )
                except Exception:
                    report["judge_errors"] += 1
                    continue  # never merge on error
                for (older, _sim), yes in zip(pool, list(flags)):
                    if yes is True:
                        target = older
                        break
            if target is None:
                continue
            gone.add(node["id"])
            plan.append((target, node))
        # Phase 2: apply each pair in a short transaction under the lock, skipping a
        # pair whose nodes vanished or changed since phase 1.
        touched: set = set()  # survivors already changed by one of our own merges
        for target, node in plan:
            pair = {"user": uid, "node_type": node["node_type"],
                    "kept": str(target["id"]), "removed": str(node["id"])}
            if dry_run:
                status = "merged"
                if _unsafe_preview(target, node):
                    status = "skipped"
            else:
                async with store.session() as s:
                    await store.lock_scope("self", uid, session=s)
                    expect = {node["id"]: self_text_hash(node)}
                    if target["id"] not in touched:
                        expect[target["id"]] = self_text_hash(target)
                    status = await store.merge_self_pair(
                        target, node, expect=expect, session=s
                    )
                    if status == "merged":
                        touched.add(target["id"])
            if status == "merged":
                pair["text_from"] = _text_side(target, node)
                report["pairs"].append(pair)
                report["merged"] += 1
            else:
                pair["reason"] = status
                report["skipped_pairs"].append(pair)
                report["skipped"] += 1
        if not dry_run and any(p["user"] == uid for p in report["pairs"]):
            changed.append(uid)
    if changed:
        if compiler is None:
            from knowledge_graph.compiler import GraphCompiler

            compiler = GraphCompiler(store)
        for uid in changed:
            await compiler.self_changed(uid)
        from events.resource_events import flush_resource_events

        await flush_resource_events()
    return report


def _text_side(keep: Dict[str, Any], dup: Dict[str, Any]) -> str:
    """Which side's wording survives a merge: ``older``/``newer`` and why (never the
    text itself)."""
    from knowledge_graph.self_model import evidence_summary, text_is_entitled

    kp, dp = keep.get("provenance") or {}, dup.get("provenance") or {}
    k_exp, d_exp = evidence_summary(kp)["explicit"], evidence_summary(dp)["explicit"]
    k_ok = text_is_entitled(kp.get("self"))
    d_ok = text_is_entitled(dp.get("self"))
    if k_exp and d_exp:
        return "newer (explicit)"
    if k_exp or d_exp:
        return "newer (explicit)" if d_exp else "older (explicit)"
    if d_ok and not k_ok:
        return "newer (clean reflection)"
    return "older (clean reflection)" if k_ok else "older (not clean)"


def _unsafe_preview(keep: Dict[str, Any], dup: Dict[str, Any]) -> bool:
    """Dry-run twin of the store's safety check: would the merged node be active on
    text no clean or explicit sighting backs?"""
    from knowledge_graph.self_model import (
        evaluate_gate, evidence_summary, merge_self_provenance, text_is_entitled,
    )

    kp, dp = keep.get("provenance") or {}, dup.get("provenance") or {}
    k_exp, d_exp = evidence_summary(kp)["explicit"], evidence_summary(dp)["explicit"]
    k_ok, d_ok = text_is_entitled(kp.get("self")), text_is_entitled(dp.get("self"))
    take_dup = True if (k_exp and d_exp) else d_exp if (k_exp or d_exp) else (d_ok and not k_ok)
    ok = (d_exp or d_ok) if take_dup else (k_exp or k_ok)
    merged = merge_self_provenance(kp.get("self"), dp.get("self"), replace_text=take_dup)
    return bool(evaluate_gate({"self": merged}, keep["node_type"]) and not ok)
