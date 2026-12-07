"""Chat-specific API endpoints."""

from typing import List, Optional

from database.database import get_database_manager
from database.repository import KnowledgeRepository
from fastapi import APIRouter, Depends, HTTPException
from middleware.auth_middleware import get_current_user
from services.chat_history import load_visible_messages
from services.chat_service import ChatService
from pydantic import BaseModel

router = APIRouter(prefix="/api/chats", tags=["chats"])


class FileAttachment(BaseModel):
    """File attachment model."""

    file_id: str
    name: str
    description: str | None = None
    size: int | None = None


class ChatMessage(BaseModel):
    """Chat message model."""

    role: str
    text: str
    created_at: str | None
    message_type: str | None = None
    tool_name: str | None = None
    tool_args: dict | None = None
    attachments: List[FileAttachment] | None = None
    source: dict | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    agent: str | None = None
    status: str | None = None


class ChatMessagesResponse(BaseModel):
    """Response model for chat messages."""

    chat_id: str
    messages: List[ChatMessage]


@router.get("/{chat_id}/messages", response_model=ChatMessagesResponse)
async def get_chat_messages(
    chat_id: str,
    limit: Optional[int] = None,
    offset: int = 0,
    current_user=Depends(get_current_user),
):
    """
    Retrieves messages for a specific chat.

    Args:
        chat_id: The chat ID to retrieve messages for
        limit: Maximum number of messages to return (default: all of them;
            the web UI loads a chat in one request, so a default cap would
            silently hide the newest messages of a long chat)
        offset: Number of messages to skip for pagination (default: 0)

    Returns:
        List of chat messages

    Raises:
        HTTPException: 404 if chat not found, 500 on database error
    """
    try:
        # Get database manager and connect
        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()

        repository = KnowledgeRepository(db_manager)

        # A chat owned by someone else is reported as not found (404, not 403)
        chat_service = ChatService(repository)
        if await chat_service.user_owns_chat(chat_id, current_user.id) is False:
            raise HTTPException(status_code=404, detail="Chat not found")

        visible = await load_visible_messages(
            repository, chat_id, limit=limit, offset=offset, user_id=str(current_user.id)
        )
        message_list = [
            ChatMessage(
                role=m["role"],
                text=m["text"],
                created_at=m["created_at"],
                message_type=m["message_type"],
                tool_name=m["tool_name"],
                tool_args=m["tool_args"],
                attachments=(
                    [FileAttachment(**a) for a in m["attachments"]]
                    if m["attachments"]
                    else None
                ),
                source=m.get("source"),
                call_id=m.get("call_id"),
                parent_call_id=m.get("parent_call_id"),
                agent=m.get("agent"),
                status=m.get("status"),
            )
            for m in visible
        ]

        return ChatMessagesResponse(chat_id=chat_id, messages=message_list)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
