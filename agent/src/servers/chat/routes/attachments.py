"""Chat attachments: files attached to a message, kept in the document store.

``POST /api/chats/{chat_id}/attachments`` (multipart ``file``; the chat must be the caller's,
else 404). Documents (txt, md, markdown, rst, csv, pdf, docx), text and code (json, xml, yaml,
yml, toml, ini, cfg, conf, log, py, js, ts, java, c, cpp, h, hpp, go, rs, rb, php, sh, sql,
html, css: html and css are stored and searched as plain text and never served as html) and
images (png, jpg, jpeg, gif, webp, bmp; a vision model describes them, see
``knowledge_graph/attachments.py``) up to 10 MB; anything else is a 415. Returns ``{id,
filename, status, chunks, kind, bytes, description}``: ``id`` is the document id (send it as the
message's ``file_id``), ``status`` is ``created`` or ``unchanged`` (the same bytes were already
stored), ``kind`` is ``text`` or ``image``, ``description`` the model-written image description
or null; ``kept`` / ``collection_id`` are the document's current state (an upload that dedups
onto a kept document reports ``kept: true``). The size cap is checked before the body is read (see ``routes/documents.py``).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from database.auth_models import User
from database.database import get_database_manager
from database.repository import KnowledgeRepository
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from middleware.auth_middleware import get_current_active_user
from services.chat_service import ChatService

from knowledge_graph import attachments as att
from knowledge_graph import documents as docs
from servers.chat.routes import documents as doc_routes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chats", tags=["attachments"], route_class=doc_routes._SizeGuardRoute)


async def _owns_chat(user_id: str, chat_id: str) -> bool:
    db_manager = get_database_manager()
    if not db_manager.engine:
        await db_manager.connect()
    owned = await ChatService(KnowledgeRepository(db_manager)).user_owns_chat(chat_id, user_id)
    return owned is True


async def attach_file(
    user_id: str, chat_id: str, filename: str, data: bytes
) -> Dict[str, Any]:
    """Store one attachment (and its history link); raises ``HTTPException``."""
    if len(data) > docs.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 10 MB")
    if att.kind_for(filename) is None:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type; allowed: " + ", ".join(sorted(att.ALLOWED_EXTENSIONS)),
        )
    try:
        out = await att.store_attachment(
            user_id, chat_id, filename, data,
            store=doc_routes._store(), embed_batch=doc_routes._embed_batch,
        )
    except docs.DocumentTooLarge as e:
        raise HTTPException(status_code=413, detail=str(e))
    except docs.UnsupportedDocument as e:
        raise HTTPException(status_code=415, detail=str(e))
    except docs.DocumentError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception:
        logger.warning("attachment upload failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not store the attachment")
    try:
        repository = KnowledgeRepository(get_database_manager())
        await att.ensure_message_stub(repository, out["id"], out["filename"], out["bytes"], out["description"], chat_id)
    except Exception:
        logger.warning("could not link the attachment", exc_info=True)
    return out


@router.post("/{chat_id}/attachments")
async def upload_attachment(
    chat_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    uid = str(current_user.id)
    if not await _owns_chat(uid, chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    name = docs._clean_filename(file.filename or "")
    if att.kind_for(name) is None:
        raise HTTPException(
            status_code=415,
            detail="Unsupported file type; allowed: " + ", ".join(sorted(att.ALLOWED_EXTENSIONS)),
        )
    data = await file.read(docs.MAX_FILE_BYTES + 1)
    return await attach_file(uid, chat_id, name, data)
