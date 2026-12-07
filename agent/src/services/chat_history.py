"""Plain functions that read chat data for a user (shared by REST routes and MCP tools)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from database.repository import KnowledgeRepository

logger = logging.getLogger(__name__)

# Large tool results (>50KB) slow down rendering and bloat responses.
MAX_TOOL_RESULT_SIZE = 50000


async def list_user_chats(
    repository: KnowledgeRepository,
    user_id: str,
    limit: Optional[int] = None,
    offset: int = 0,
    include_archived: bool = False,
) -> List[Dict[str, Any]]:
    """The user's chats (dicts with chat_id, chat_name, created_at, updated_at, ...)."""
    return await repository.get_user_chats(
        user_id=user_id,
        limit=limit,
        offset=offset,
        include_archived=include_archived,
    )


async def _document_is_users(repository: Any, user_id: Optional[str], doc_id: Any) -> bool:
    if not user_id:
        return False
    try:
        import uuid

        from knowledge_graph.store import KGStore

        store = KGStore(repository.db_manager)
        return await store.get_document(str(user_id), uuid.UUID(str(doc_id))) is not None
    except Exception:
        logger.warning("could not check attachment owner", exc_info=True)
        return False


async def load_visible_messages(
    repository: KnowledgeRepository,
    chat_id: str,
    limit: Optional[int] = None,
    offset: int = 0,
    user_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Stored messages of a chat as plain dicts, internal ones filtered out.

    The caller must already have checked that the user owns the chat and passes ``user_id``:
    an attachment that is a document-store stub is shown only when that document is the
    user's (without a ``user_id`` such attachments are left out). Each dict has
    id, role, text, created_at, message_type, tool_name, tool_args, attachments
    (list of dicts or None) and source (who sent it, when not the web UI).
    """
    messages = await repository.get_chat_messages(chat_id, limit=limit, offset=offset)

    # Batch load all attachments in one query (avoid N+1).
    message_ids = [msg.id for msg in messages]
    all_attachment_edges = []
    if message_ids:
        try:
            from database.models import Edge
            from sqlalchemy import select

            db_manager = repository.db_manager
            async with db_manager.get_session() as session:
                stmt = select(Edge).filter(
                    Edge.source_id.in_(message_ids),
                    Edge.edge_type == "HAS_ATTACHMENT",
                )
                result = await session.execute(stmt)
                all_attachment_edges = result.scalars().all()
                for edge in all_attachment_edges:
                    session.expunge(edge)
        except Exception as e:
            logger.warning(f"Error batch loading attachments: {e}")

    attachment_lookup: Dict[str, List[str]] = {}
    for edge in all_attachment_edges:
        attachment_lookup.setdefault(edge.source_id, []).append(edge.target_id)

    message_list: List[Dict[str, Any]] = []
    for msg in messages:
        properties = msg.properties or {}
        is_internal = properties.get("internal", False)
        message_type = properties.get("message_type", "message")

        # Skip internal messages (identity prompts, summaries, etc.)
        if is_internal or message_type == "internal":
            continue

        if not isinstance(properties, dict):
            logger.error(
                "Message %s has invalid properties type: %s. Expected dict, got %s",
                msg.id,
                type(properties),
                properties,
            )
            properties = {}

        role = properties.get("role")
        if isinstance(role, str):
            role = role.strip().lower()
        if role not in ("user", "model"):
            # Legacy message created before role tracking: default to "user".
            logger.debug(
                "Legacy message %s missing role property. Defaulting to 'user'. "
                "Properties: %s",
                msg.id,
                properties,
            )
            role = "user"
        else:
            logger.debug("Message %s has role '%s'", msg.id, role)

        text = msg.content or ""
        tool_name = properties.get("tool_name")
        tool_args = properties.get("tool_args")

        if message_type == "tool_result" and len(text) > MAX_TOOL_RESULT_SIZE:
            truncated_size = len(text)
            text = (
                text[:MAX_TOOL_RESULT_SIZE]
                + f"\n\n... [Output truncated: {truncated_size:,} bytes total, showing first {MAX_TOOL_RESULT_SIZE:,} bytes]"
            )

        attachments: List[Dict[str, Any]] = []
        for file_id in attachment_lookup.get(msg.id, []):
            try:
                file_node = await repository.get_node(file_id)
                if file_node:
                    file_props = file_node.properties or {}
                    if file_props.get("document_id") and not await _document_is_users(
                        repository, user_id, file_props["document_id"]
                    ):
                        continue
                    attachments.append(
                        {
                            "file_id": file_node.id,
                            "name": file_props.get("file_name", "unknown"),
                            "description": file_props.get("ai_description"),
                            "size": file_props.get("file_size"),
                        }
                    )
            except Exception as e:
                logger.warning(f"Error fetching file node {file_id}: {e}")

        message_list.append(
            {
                "id": msg.id,
                "role": role,
                "text": text,
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
                "message_type": message_type,
                "tool_name": tool_name,
                "tool_args": tool_args,
                "attachments": attachments or None,
                "source": properties.get("source"),
                "call_id": properties.get("call_id"),
                "parent_call_id": properties.get("parent_call_id"),
                "agent": properties.get("agent"),
                "status": properties.get("status"),
            }
        )
    return message_list
