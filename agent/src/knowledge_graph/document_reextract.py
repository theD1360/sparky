"""Rebuild the passages of stored documents from their original files.

Keeps the document id, so collections, team sharing, the uploader and Brain links stay;
only the text-derived parts change (passages, summary, embedding, ``chunks``/``chars``).
Documents without a stored original, plans, generated documents and image descriptions
(nothing to parse) are skipped.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any, Callable, Dict, List, Optional

from knowledge_graph import document_files as _files
from knowledge_graph import documents as D

logger = logging.getLogger(__name__)

PARSABLE_EXTENSIONS = frozenset(D.ALLOWED_EXTENSIONS + _files.EXTRA_TEXT_EXTENSIONS)


def _status(row: Dict[str, Any], status: str, new: Optional[int] = None, reason: str = "") -> Dict[str, Any]:
    prov = row.get("provenance") if isinstance(row.get("provenance"), dict) else {}
    return {
        "status": status, "doc_id": row.get("id"), "user_id": row.get("user_id"),
        "filename": row.get("filename") or prov.get("filename") or "",
        "old_chunks": int(row.get("chunks") or prov.get("chunks") or 0),
        "new_chunks": new, "reason": reason,
    }


def _skip_reason(row: Dict[str, Any]) -> str:
    prov = row.get("provenance") if isinstance(row.get("provenance"), dict) else {}
    if prov.get("source", "uploaded") not in ("uploaded", "chat_upload"):
        return "generated document"
    if prov.get("kind") == "plan" or prov.get("plan_id"):
        return "plan"
    ext = (prov.get("ext") or os.path.splitext((row.get("filename") or "").lower())[1]).lower()
    if ext not in PARSABLE_EXTENSIONS:
        return f"nothing to parse ({ext or 'no extension'})"
    if prov.get("chunk_kind") or prov.get("parsed_text"):
        return "text did not come from the file"
    if not prov.get("stored") or not prov.get("doc_hash"):
        return "no stored original"
    return ""


async def reextract_document(
    store: Any, user_id: str, doc_row_or_id: Any, *,
    embed_batch: Callable[[List[str]], List[List[float]]], dry_run: bool = False,
) -> Dict[str, Any]:
    """Re-parse one document of ``user_id`` from its original and replace its passages.
    ``doc_row_or_id`` is a row from ``list_document_rows`` or a document id. Returns
    ``{status: reextracted|skipped|failed|dry_run, old_chunks, new_chunks, reason, ...}``."""
    if isinstance(doc_row_or_id, dict):
        row = doc_row_or_id
    else:
        want = str(doc_row_or_id)
        row = next(
            (r for r in await store.list_document_rows(user_id=user_id) if str(r["id"]) == want),
            None,
        )
        if row is None:
            return {"status": "skipped", "doc_id": want, "user_id": user_id, "filename": "",
                    "old_chunks": 0, "new_chunks": None, "reason": "not found"}
    if row.get("user_id") != user_id:
        return _status(row, "skipped", reason="not this user's document")
    reason = _skip_reason(row)
    if reason:
        return _status(row, "skipped", reason=reason)
    prov = row["provenance"]
    doc_hash = prov["doc_hash"]
    data = await asyncio.to_thread(_files.read_original, user_id, doc_hash)
    if data is None:
        return _status(row, "skipped", reason="original file is missing")
    filename = row.get("filename") or prov.get("filename") or ""
    try:
        text = await asyncio.to_thread(D.parse_document, filename, data)
        chunks = D.chunk_text(text) if text.strip() else []
        if not chunks:
            return _status(row, "failed", reason="no text could be extracted")
        if len(chunks) > D.MAX_CHUNKS_PER_DOCUMENT:
            return _status(row, "failed", reason=f"would make {len(chunks)} passages")
        if dry_run:
            return _status(row, "dry_run", len(chunks))
        texts = [D.embedding_text(filename, c) for c in chunks]
        vectors: List[List[float]] = []
        for i in range(0, len(texts), D.EMBED_BATCH):
            vectors.extend(await asyncio.to_thread(embed_batch, texts[i:i + D.EMBED_BATCH]))
        if len(vectors) != len(texts) or any(not v or not any(v) for v in vectors):
            return _status(row, "failed", reason="embedding is unavailable")
    except D.DocumentError as e:
        return _status(row, "failed", reason=str(e))
    except Exception as e:  # one bad file must not stop a batch
        logger.warning("re-extracting a document failed", exc_info=True)
        return _status(row, "failed", reason=f"{type(e).__name__}: {e}")

    doc_update = {
        "summary": " ".join(text[:D.DOC_SUMMARY_CHARS * 2].split())[:D.DOC_SUMMARY_CHARS],
        "embedding": vectors[0],
        "chunks": len(chunks), "chars": len(text),
    }
    rows = [
        {
            "label": D.chunk_label(filename, c),
            "summary": c.text,
            "embedding": vec,
            "provenance": {
                "origin": D.ORIGIN_DOCUMENT, "doc_hash": doc_hash, "filename": filename,
                "chunk_index": c.index, "start": c.start, "end": c.end, "heading": c.heading,
            },
        }
        for c, vec in zip(chunks, vectors)
    ]
    ok = await store.replace_document_text(
        user_id, uuid.UUID(str(row["id"])), doc_update=doc_update, chunks=rows
    )
    if not ok:
        return _status(row, "skipped", reason="not found")
    return _status(row, "reextracted", len(chunks))


async def reextract_all(
    store: Any, *, user_id: Optional[str] = None, ext: Optional[str] = None,
    embed_batch: Callable[[List[str]], List[List[float]]], dry_run: bool = False,
    on_result: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> List[Dict[str, Any]]:
    """Re-extract every eligible document (of ``user_id``, or of all users), optionally only
    those with extension ``ext`` (``.pdf``). ``dry_run`` parses but writes nothing."""
    want = None
    if ext:
        want = ext.lower() if ext.startswith(".") else "." + ext.lower()
    results: List[Dict[str, Any]] = []
    for row in await store.list_document_rows(user_id=user_id):
        prov = row.get("provenance") if isinstance(row.get("provenance"), dict) else {}
        if want and (prov.get("ext") or os.path.splitext((row.get("filename") or "").lower())[1]).lower() != want:
            continue
        res = await reextract_document(
            store, row["user_id"], row, embed_batch=embed_batch, dry_run=dry_run
        )
        results.append(res)
        if on_result:
            on_result(res)
    return results
