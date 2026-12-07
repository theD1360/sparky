"""Document pilot: measure retrieval over a user's ingested documents.

Usage (inside the server container):

    python scripts/doc_pilot_eval.py --user-id <USER_ID> --questions q.json [--k 5] [--min-similarity 0.3] [--json out.json]

``q.json`` is a list of
``{"question": str, "answerable": bool, "expect": [{"filename": str, "contains": str}],
"exact_term": bool}``. A hit is any top-k chunk whose filename equals the expected one
and whose text contains the substring (case-insensitive). For each mode (vector, hybrid)
it prints recall@k over the answerable questions, recall@k over the ``exact_term``
subset, MRR, and the distribution (min / median / max) of the best cosine similarity for
answerable vs unanswerable questions, to help pick a threshold below which the agent
should say "not in the documents". The similarity floor is the production one (``SPARKY_DOCUMENT_MIN_SIMILARITY``, default
0.3) unless ``--min-similarity`` is given; it is printed in the report. Uses ``SPARKY_DB_URL``; reads only the user's chunks.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

MODES = ("vector", "hybrid")


def is_hit(hit: Dict[str, Any], expect: List[Dict[str, str]]) -> bool:
    prov = hit.get("provenance") or {}
    text = (hit.get("summary") or "").lower()
    return any(
        prov.get("filename") == e.get("filename")
        and (e.get("contains") or "").lower() in text
        for e in expect
    )


def first_hit_rank(hits: List[Dict[str, Any]], expect: List[Dict[str, str]]) -> Optional[int]:
    for i, h in enumerate(hits):
        if is_hit(h, expect):
            return i + 1
    return None


def _dist(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"min": None, "median": None, "max": None, "n": 0}
    return {
        "min": min(values), "median": statistics.median(values), "max": max(values), "n": len(values),
    }


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """``rows``: per question ``answerable``, ``exact_term``, ``rank`` (None = missed),
    ``top_similarity`` (best cosine in the top-k, None when nothing came back)."""
    ans = [r for r in rows if r["answerable"]]
    exact = [r for r in ans if r["exact_term"]]

    def recall(rs):
        return sum(1 for r in rs if r["rank"]) / len(rs) if rs else None

    return {
        "answerable": len(ans),
        "recall_at_k": recall(ans),
        "exact_term": len(exact),
        "exact_term_recall_at_k": recall(exact),
        "mrr": (sum(1 / r["rank"] for r in ans if r["rank"]) / len(ans)) if ans else None,
        "top_similarity_answerable": _dist([r["top_similarity"] for r in ans if r["top_similarity"] is not None]),
        "top_similarity_unanswerable": _dist(
            [r["top_similarity"] for r in rows if not r["answerable"] and r["top_similarity"] is not None]
        ),
    }


def _fmt(v: Optional[float]) -> str:
    return "  n/a" if v is None else f"{v:5.2f}"


def print_table(k: int, floor: float, results: Dict[str, Dict[str, Any]]) -> None:
    print(f"\nretrieval, k={k}, similarity floor={floor:.2f}")
    print(f"{'mode':8} {'recall@k':>9} {'exact@k':>8} {'MRR':>6}")
    for mode, r in results.items():
        print(f"{mode:8} {_fmt(r['recall_at_k']):>9} {_fmt(r['exact_term_recall_at_k']):>8} {_fmt(r['mrr']):>6}")
    print("\nbest cosine similarity in the top-k (min / median / max)")
    for mode, r in results.items():
        for label, key in (("answerable", "top_similarity_answerable"), ("unanswerable", "top_similarity_unanswerable")):
            d = r[key]
            print(f"{mode:8} {label:13} n={d['n']:3}  {_fmt(d['min'])} / {_fmt(d['median'])} / {_fmt(d['max'])}")


async def run(
    user_id: str, questions: List[Dict[str, Any]], k: int, min_similarity: float
) -> Dict[str, Any]:
    from database.database import DatabaseManager
    from database.embeddings import EmbeddingManager

    from knowledge_graph.store import KGStore

    manager = DatabaseManager(db_url=os.getenv("SPARKY_DB_URL"))
    await manager.connect()
    store = KGStore(manager)
    embedder = EmbeddingManager.get_instance()
    results: Dict[str, Dict[str, Any]] = {}
    detail: Dict[str, List[Dict[str, Any]]] = {m: [] for m in MODES}
    try:
        vectors = await asyncio.to_thread(embedder.embed_batch, [q["question"] for q in questions])
        for mode in MODES:
            rows = []
            for q, vec in zip(questions, vectors):
                hits = await store.search_doc_chunks(
                    user_id, vec, q["question"], k=k, min_similarity=min_similarity, mode=mode
                )
                sims = [h["similarity"] for h in hits if h.get("similarity") is not None]
                rows.append({
                    "question": q["question"],
                    "answerable": bool(q.get("answerable", True)),
                    "exact_term": bool(q.get("exact_term", False)),
                    "rank": first_hit_rank(hits, q.get("expect") or []) if q.get("answerable", True) else None,
                    "top_similarity": max(sims) if sims else None,
                })
            detail[mode] = rows
            results[mode] = summarise(rows)
    finally:
        await manager.close()
    return {"k": k, "min_similarity": min_similarity, "summary": results, "questions": detail}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--user-id", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument(
        "--min-similarity", type=float, default=None,
        help="similarity floor (default: SPARKY_DOCUMENT_MIN_SIMILARITY, else 0.3)",
    )
    ap.add_argument("--json", dest="json_out")
    args = ap.parse_args(argv)
    questions = json.loads(Path(args.questions).read_text())
    floor = (
        args.min_similarity if args.min_similarity is not None
        else float(os.getenv("SPARKY_DOCUMENT_MIN_SIMILARITY") or 0.3)
    )
    out = asyncio.run(run(args.user_id, questions, args.k, floor))
    print_table(args.k, floor, out["summary"])
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(out, indent=2))
        print(f"\nwrote {args.json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
