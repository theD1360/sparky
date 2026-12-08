"""Uploaded documents (a retrieval pilot), per user.

``POST /api/documents``: multipart ``file`` (txt, md, markdown, rst, csv, pdf, docx; at most
10 MB) and optional form field ``collection_id`` (empty = Unsorted; unknown = 404). Parsed,
chunked, embedded and stored as the caller's PRIVATE document; the original bytes are kept on
disk too (``knowledge_graph/document_files.py``). The same file (same bytes) uploaded again is a
no-op (``status: "unchanged"``, the document is not moved). Returns ``id``, ``filename``,
``status`` (``created`` | ``unchanged``), ``chunks`` and ``collection_id``.
``GET /api/documents[?collection_id=<id>|unsorted][&source=...][&kind=plan]``: the caller's documents
(id, filename, chunks, chars, uploaded_at, collection_id, stored, bytes, ext, source, reviewed, kind).
``kind`` is ``"plan"`` for a plan (see ``routes/plans.py``; also ``plan_status`` and ``steps``), else null.
``GET /api/documents/{id}``: one of the caller's OWN documents (the list fields) plus its
``passages`` (``index``, ``passage`` = index + 1, ``heading``, ``text``), in order; 404 otherwise.
``PATCH /api/documents/{id}`` ``{"collection_id": str|null}``: move a document; returns the item.
``GET /api/documents/{id}/file``: the original file (own documents only; 404 when not stored).
``GET /api/documents/search?q=&k=10&mode=hybrid|vector[&collection_id=<id>|unsorted]``: ranked
passages (``doc_id``, ``filename``, ``chunk_index``, ``passage`` = the section number of a
citation, ``heading``, ``text``, ``similarity``, ``score``) of the caller's own documents; 422 on
a bad ``q``/``k``/``mode``, 503 when embedding fails.
``GET|POST /api/documents/collections``, ``PATCH|DELETE /api/documents/collections/{id}``:
named folders (unique per user, case-insensitive; "Unsorted" is reserved). Deleting one moves its
documents to Unsorted.
Documents Sparky wrote (``save_document`` tool) are ``source: "generated"`` (uploads are
``"uploaded"``; the API cannot set it), carry ``reviewed`` / ``chat_id``, and stay out of search
until reviewed: ``POST /api/documents/{id}/review`` ``{"reviewed": bool}`` (422 for an upload),
``GET /api/documents?source=uploaded|generated|chat_upload``,
``GET /api/documents/search?include_generated=true``.
Chat attachments (``source: "chat_upload"``, see ``routes/attachments.py``) carry ``kept`` and
``chat_id``; they are found by search only when kept or attached to the ``chat_id`` given (the
caller's own chat, else 404): ``POST /api/documents/{id}/keep`` ``{"kept": bool, "collection_id"?:
str|null}`` (422 for any other source; a present ``collection_id`` also moves it).
``DELETE /api/documents/{id}``: delete one of the caller's OWN documents, its passages and its
original (anyone else's, or an unknown id, is a 404).

The size cap is enforced BEFORE the multipart body is read: a ``Content-Length`` over the cap
plus 64 KB of multipart overhead is a 413 (``_SizeGuardRoute``, which wraps the route handler,
since a FastAPI dependency only runs after the body has been parsed). The cap is also checked
on the bytes read. Remaining gap: a chunked request with no ``Content-Length`` is not caught
until the body is parsed (the server spools it to disk); a reverse proxy should cap request
bodies as well.

Nobody gets another user's documents, collections, files, passage text or provenance. The agent
reads documents with ``search_documents`` only (see ``knowledge_graph/documents.py``).
"""

from __future__ import annotations

import asyncio
import logging
import os
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional

from database.auth_models import User
from database.database import get_database_manager
from database.embeddings import EmbeddingManager
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.routing import APIRoute
from middleware.auth_middleware import get_current_active_user
from pydantic import BaseModel

from knowledge_graph import document_files as files
from knowledge_graph import documents as docs
from knowledge_graph.store import CollectionNameTaken, KGStore

logger = logging.getLogger(__name__)

MULTIPART_OVERHEAD = 64 * 1024


class _SizeGuardRoute(APIRoute):
    """Refuse an oversized upload from its ``Content-Length`` before the body is parsed."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            if request.method == "POST":
                try:
                    declared = int(request.headers.get("content-length") or 0)
                except ValueError:
                    declared = 0
                if declared > docs.MAX_FILE_BYTES + MULTIPART_OVERHEAD:
                    raise HTTPException(status_code=413, detail="File is larger than 10 MB")
            return await original(request)

        return handler


router = APIRouter(prefix="/api/documents", tags=["documents"], route_class=_SizeGuardRoute)

MAX_COLLECTION_NAME = 60


def _store() -> KGStore:
    return KGStore(get_database_manager())


def _embed_batch(texts: List[str]) -> List[List[float]]:
    return EmbeddingManager.get_instance().embed_batch(texts)


class CollectionBody(BaseModel):
    name: str = ""


class ReviewBody(BaseModel):
    reviewed: bool


class KeepBody(BaseModel):
    kept: bool
    collection_id: Optional[str] = None


class MoveBody(BaseModel):
    collection_id: Optional[str] = None


def _collection_item(c: Dict[str, Any]) -> Dict[str, Any]:
    created = c.get("created_at")
    return {
        "id": str(c["id"]),
        "name": c["name"],
        "documents": int(c.get("documents") or 0),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
    }


def _document_item(r: Dict[str, Any]) -> Dict[str, Any]:
    item = {
        "id": str(r["id"]),
        "filename": r["filename"],
        "chunks": r["chunks"],
        "chars": r["chars"],
        "uploaded_at": r["uploaded_at"],
        "collection_id": r.get("collection_id") or None,
        "stored": bool(r.get("stored")),
        "bytes": r.get("bytes"),
        "ext": r.get("ext"),
        "source": r.get("source") or "uploaded",
        "reviewed": r.get("reviewed"),
        "kept": r.get("kept"),
        "chat_id": r.get("chat_id"),
        "kind": r.get("kind") or None,
    }
    if item["kind"] == "plan":  # plans also carry their state
        item["plan_status"] = r.get("plan_status") or "draft"
        item["steps"] = _plan_steps(r)
    return item


def _plan_steps(r: Dict[str, Any]) -> List[Dict[str, Any]]:
    from knowledge_graph.plans import plan_view

    return plan_view(r)["steps"]


def _clean_name(raw: str) -> str:
    name = (raw or "").strip()
    if not 1 <= len(name) <= MAX_COLLECTION_NAME:
        raise HTTPException(status_code=422, detail="Name must be 1 to 60 characters")
    if len(name.splitlines()) != 1 or not name.isprintable():
        raise HTTPException(status_code=422, detail="Name must be a single line of text")
    if name.lower() == "unsorted":
        raise HTTPException(status_code=409, detail='"Unsorted" is reserved')
    return name


def _uuid_or_404(raw: str, what: str = "Collection") -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found")


async def _own_collection(store: KGStore, user_id: str, raw: Optional[str]) -> Optional[uuid.UUID]:
    """None for empty (Unsorted); the id when it is the caller's collection; else 404."""
    if raw is None or not str(raw).strip():
        return None
    cid = _uuid_or_404(raw)
    if await store.get_collection(user_id, cid) is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    return cid


async def _filter(store: KGStore, user_id: str, raw: Optional[str]) -> Optional[str]:
    """``collection_id`` query value: None (all), ``"unsorted"``, or a verified own id."""
    if raw is None or not raw.strip():
        return None
    if raw.strip().lower() == "unsorted":
        return "unsorted"
    return str(await _own_collection(store, user_id, raw))


# -- collections (registered before the /{doc_id} routes) -------------------------------


@router.get("/collections")
async def list_collections(
    current_user: User = Depends(get_current_active_user),
) -> List[Dict[str, Any]]:
    return [_collection_item(c) for c in await _store().list_collections(str(current_user.id))]


@router.post("/collections")
async def create_collection(
    body: CollectionBody, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    name = _clean_name(body.name)
    try:
        return _collection_item(await _store().create_collection(str(current_user.id), name))
    except CollectionNameTaken:
        raise HTTPException(status_code=409, detail="A collection with this name exists")


@router.patch("/collections/{collection_id}")
async def rename_collection(
    collection_id: str,
    body: CollectionBody,
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    cid = _uuid_or_404(collection_id)
    name = _clean_name(body.name)
    try:
        row = await _store().rename_collection(str(current_user.id), cid, name)
    except CollectionNameTaken:
        raise HTTPException(status_code=409, detail="A collection with this name exists")
    if row is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    return _collection_item(row)


@router.delete("/collections/{collection_id}")
async def delete_collection(
    collection_id: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    cid = _uuid_or_404(collection_id)
    moved = await _store().delete_collection(str(current_user.id), cid)
    if moved is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    return {"deleted": True, "id": str(cid), "moved": moved}


# -- documents --------------------------------------------------------------------------


@router.post("")
async def upload_document(
    file: UploadFile = File(...),
    collection_id: str = Form(""),
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    name = docs._clean_filename(file.filename or "")
    if docs._extension(name) not in docs.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type; allowed: " + ", ".join(docs.ALLOWED_EXTENSIONS),
        )
    store = _store()
    uid = str(current_user.id)
    cid = await _own_collection(store, uid, collection_id)  # 404 before the file is read
    data = await file.read(docs.MAX_FILE_BYTES + 1)  # never buffer more than the cap
    if len(data) > docs.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 10 MB")
    try:
        result = await docs.ingest_document(
            uid, name, data, store=store, embed_batch=_embed_batch,
            collection_id=str(cid) if cid else None,
        )
    except docs.CollectionNotFound:
        raise HTTPException(status_code=404, detail="Collection not found")
    except docs.DocumentTooLarge as e:
        raise HTTPException(status_code=413, detail=str(e))
    except docs.DocumentError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception:
        logger.warning("document upload failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not store the document")
    if result.status == "full":
        raise HTTPException(
            status_code=409,
            detail=f"Document limit reached ({docs.documents_max()}); delete one first",
        )
    return {
        "id": str(result.doc_id),
        "filename": result.filename,
        "status": result.status,
        "chunks": result.chunks,
        "collection_id": result.collection_id,
    }


@router.get("")
async def list_documents(
    collection_id: Optional[str] = Query(None),
    source: Optional[str] = Query(None, pattern="^(uploaded|generated|chat_upload)$"),
    kind: Optional[str] = Query(None, pattern="^plan$"),
    current_user: User = Depends(get_current_active_user),
) -> List[Dict[str, Any]]:
    store = _store()
    uid = str(current_user.id)
    scope = await _filter(store, uid, collection_id)
    return [
        _document_item(r)
        for r in await store.list_documents(uid, collection=scope, source=source, kind=kind)
    ]


@router.get("/search")
async def search_documents(
    q: str = Query(..., min_length=1, max_length=500),
    k: int = Query(10, ge=1, le=25),
    mode: str = Query(None, pattern="^(hybrid|vector)$"),
    collection_id: Optional[str] = Query(None),
    include_generated: bool = Query(False),
    chat_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_active_user),
) -> List[Dict[str, Any]]:
    """Ranked passages of the caller's own documents (same rules as ``search_documents``)."""
    q = " ".join(q.split())
    if not q:
        raise HTTPException(status_code=422, detail="q must not be blank")
    store = _store()
    uid = str(current_user.id)
    scope = await _filter(store, uid, collection_id)
    if chat_id:
        from servers.chat.routes.attachments import _owns_chat

        if not await _owns_chat(uid, chat_id):
            raise HTTPException(status_code=404, detail="Chat not found")
    try:
        vectors = await asyncio.wait_for(asyncio.to_thread(_embed_batch, [q]), 30)
        embedding = vectors[0] if vectors else None
        if not embedding or not any(embedding):
            raise ValueError("empty embedding")
    except Exception:
        logger.warning("document search: embedding failed", exc_info=True)
        raise HTTPException(status_code=503, detail="Search is unavailable: embedding failed")
    hits = await store.search_doc_chunks(
        uid, embedding, q, k=k,
        min_similarity=docs.min_similarity(), mode=mode or docs.default_search_mode(),
        collection=scope, include_generated=include_generated,
        chat_id=chat_id or None,
    )
    out = []
    for h in hits:
        prov = h.get("provenance") if isinstance(h.get("provenance"), dict) else {}
        index = int(prov.get("chunk_index") or 0)
        sim = h.get("similarity")
        out.append({
            "doc_id": str(prov.get("doc_id") or ""),
            "filename": " ".join(str(prov.get("filename") or "document").split()),
            "chunk_index": index,
            "passage": index + 1,
            "heading": prov.get("heading") or None,
            "text": h.get("summary") or "",
            "similarity": float(sim) if sim is not None else None,
            "score": float(h.get("score") or 0.0),
            "source": h.get("source") or "uploaded",
            "reviewed": h.get("reviewed"),
            "kept": h.get("kept"),
            "chat_id": h.get("chat_id"),
        })
    return out


@router.get("/{doc_id}")
async def get_document_detail(
    doc_id: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    store = _store()
    uid = str(current_user.id)
    parsed = _uuid_or_404(doc_id, "Document")
    row = await store.get_document(uid, parsed)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    chunks = await store.list_doc_chunks(uid, parsed)
    return {
        **_document_item(row),
        "passages": [
            {
                "index": int(c["chunk_index"]),
                "passage": int(c["chunk_index"]) + 1,
                "heading": c.get("heading") or None,
                "text": c.get("text") or "",
            }
            for c in chunks
        ],
    }


@router.patch("/{doc_id}")
async def move_document(
    doc_id: str, body: MoveBody, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    store = _store()
    uid = str(current_user.id)
    parsed = _uuid_or_404(doc_id, "Document")
    cid = await _own_collection(store, uid, body.collection_id)
    if not await store.set_document_collection(uid, parsed, cid):
        raise HTTPException(status_code=404, detail="Document not found")
    row = await store.get_document(uid, parsed)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _document_item(row)


@router.post("/{doc_id}/review")
async def review_document(
    doc_id: str, body: ReviewBody, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    store = _store()
    uid = str(current_user.id)
    parsed = _uuid_or_404(doc_id, "Document")
    doc = await store.get_document(uid, parsed)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.get("source") != "generated":
        raise HTTPException(status_code=422, detail="Only documents written by Sparky can be reviewed")
    if doc.get("kind") == "plan":
        raise HTTPException(status_code=422, detail="Approve a plan with POST /api/plans/{id}/approve")
    await store.set_document_reviewed(uid, parsed, body.reviewed)
    row = await store.get_document(uid, parsed)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _document_item(row)


@router.post("/{doc_id}/keep")
async def keep_document(
    doc_id: str, body: KeepBody, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    """Keep (or un-keep) a chat attachment; ``collection_id`` (present in the body, null =
    Unsorted) also files it in a collection."""
    store = _store()
    uid = str(current_user.id)
    parsed = _uuid_or_404(doc_id, "Document")
    doc = await store.get_document(uid, parsed)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.get("source") != "chat_upload":
        raise HTTPException(status_code=422, detail="Only chat attachments can be kept")
    move = "collection_id" in body.model_fields_set
    cid = await _own_collection(store, uid, body.collection_id) if move else None
    await store.set_document_kept(uid, parsed, body.kept)
    if move:
        await store.set_document_collection(uid, parsed, cid)
    row = await store.get_document(uid, parsed)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _document_item(row)


def _content_disposition(kind: str, filename: str) -> str:
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;' else "_" for c in filename) or "document"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"


@router.get("/{doc_id}/file")
async def get_document_file(
    doc_id: str, current_user: User = Depends(get_current_active_user)
) -> Response:
    uid = str(current_user.id)
    parsed = _uuid_or_404(doc_id, "Document")
    doc = await _store().get_document(uid, parsed)
    if doc is None or not doc.get("stored") or not doc.get("doc_hash"):
        raise HTTPException(status_code=404, detail="Document not found")
    data = await asyncio.to_thread(files.read_original, uid, doc["doc_hash"])
    if data is None:
        raise HTTPException(status_code=404, detail="Document not found")
    ext = os.path.splitext(doc["filename"].lower())[1]
    return Response(
        content=data,
        media_type=files.mime_for(ext),
        headers={
            "Content-Disposition": _content_disposition(
                "inline" if ext in files.INLINE_EXTENSIONS else "attachment", doc["filename"]
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


@router.delete("/{doc_id}")
async def delete_document(
    doc_id: str,
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    parsed = _uuid_or_404(doc_id, "Document")
    if not await docs.remove_document(str(current_user.id), parsed, store=_store()):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "id": str(parsed)}
