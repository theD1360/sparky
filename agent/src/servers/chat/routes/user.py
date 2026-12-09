"""User-related API endpoints."""

import logging
import os
from typing import Any, Dict, List, Optional

from database.database import get_database_manager
from database.repository import KnowledgeRepository
from events.resource_events import emit_resource_event
from fastapi import APIRouter, Depends, HTTPException, status
from middleware.auth_middleware import get_current_user
from pydantic import BaseModel, Field
from services.chat_history import list_user_chats
from services.chat_service import ChatService
from services.model_catalog import is_allowed_model, resolve_chat_model
from services.url_guard import avalidate_outbound_url
from services.user_mcp import (
    extras_list_to_map,
    list_system_servers_readonly,
    map_to_extras_list,
    mask_extra_servers,
    normalize_remote_definition,
    short_tool_description,
    system_server_names,
    probe_remote_server,
)
from services.user_service import UserService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/user", tags=["user"])


class ScheduledTaskMarker(BaseModel):
    """Which scheduled-task run produced a chat."""

    task_id: str
    run_id: str


class ChatInfo(BaseModel):
    """Chat information response model."""

    chat_id: str
    chat_name: str
    created_at: str | None
    updated_at: str | None
    archived: bool = False
    model: Optional[str] = None
    scheduled_task: Optional[ScheduledTaskMarker] = None
    learning_enabled: bool = True
    # Someone other than the owner is driving this chat (None = the owner).
    speaker: Optional[str] = None
    # Assistant messages saved after the user last viewed the chat (0 for legacy chats).
    unread_count: int = 0
    unread: bool = False


class UserChatsResponse(BaseModel):
    """Response model for user chats."""

    user_id: str
    chats: List[ChatInfo]


class UpdateChatNameRequest(BaseModel):
    """Request model for updating chat name."""

    chat_name: str


class UpdateChatLearningRequest(BaseModel):
    """Request model for the per-chat "Don't learn from this chat" flag."""

    enabled: bool


class UpdateChatSpeakerRequest(BaseModel):
    """Request model for the per-chat "someone else is talking" name."""

    speaker: Optional[str] = Field(default=None, max_length=200)


class UpdateChatModelRequest(BaseModel):
    """Request model for updating chat LLM model."""

    model: str = Field(..., min_length=1)


class UserMCPServerDefinition(BaseModel):
    """Remote-only MCP server definition for user extras."""

    name: Optional[str] = None
    url: Optional[str] = None
    type: Optional[str] = None
    transport: Optional[str] = None
    headers: Optional[Dict[str, str]] = None
    bearerToken: Optional[str] = None
    description: Optional[str] = None


class TestMCPServerRequest(UserMCPServerDefinition):
    """Definition to try; ``server_name`` names a saved server whose token may be reused."""

    __test__ = False
    server_name: Optional[str] = None


async def _ensure_db() -> KnowledgeRepository:
    db_manager = get_database_manager()
    if not db_manager.engine:
        await db_manager.connect()
    return KnowledgeRepository(db_manager)


async def _require_chat_owner(
    chat_service: ChatService, chat_id: str, user_id: str
) -> None:
    """404 when the chat belongs to someone else (never confirms existence)."""
    if await chat_service.user_owns_chat(chat_id, user_id) is False:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")


async def _get_connection_manager():
    from servers.chat.chat_server import _connection_manager

    return _connection_manager


@router.get("/{user_id}/chats", response_model=UserChatsResponse)
async def get_user_chats(
    user_id: str,
    limit: int = 100,
    offset: int = 0,
    include_archived: bool = False,
    current_user=Depends(get_current_user),
):
    """Retrieves all chats for a specific user across all their sessions."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only access your own chats",
        )

    try:
        repository = await _ensure_db()
        chats = await list_user_chats(
            repository,
            user_id=user_id,
            limit=limit,
            offset=offset,
            include_archived=include_archived,
        )

        if not chats and offset == 0:
            user_node = await repository.get_node(f"user:{user_id}")
            if not user_node:
                raise HTTPException(
                    status_code=404, detail=f"User '{user_id}' not found"
                )

        chat_infos = [
            ChatInfo(
                chat_id=chat["chat_id"],
                chat_name=chat["chat_name"],
                created_at=chat["created_at"],
                updated_at=chat["updated_at"],
                archived=chat.get("archived", False),
                model=chat.get("model"),
                scheduled_task=chat.get("scheduled_task"),
                learning_enabled=chat.get("learning_enabled", True),
                speaker=chat.get("speaker"),
                unread_count=chat.get("unread_count", 0),
                unread=chat.get("unread_count", 0) > 0,
            )
            for chat in chats
        ]

        return UserChatsResponse(user_id=user_id, chats=chat_infos)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def set_chat_model_impl(user_id: str, chat_id: str, model: str) -> Dict[str, Any]:
    """Set a chat's LLM model and live-swap the active session (REST and MCP tool)."""
    model_name = model.strip()
    if not is_allowed_model(model_name):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Model '{model_name}' is not allowed",
        )
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    chat = await chat_service.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    props = chat.properties or {}
    if props.get("user_id") and props.get("user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chat does not belong to this user",
        )

    updated = await chat_service.set_chat_model(chat_id, model_name)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    cm = await _get_connection_manager()
    await cm.set_chat_model(user_id, chat_id, model_name)
    await emit_resource_event("chat", "updated", id=chat_id, user_id=user_id)

    return {
        "chat_id": chat_id,
        "model": model_name,
        "effective_model": resolve_chat_model(model_name),
    }


@router.put("/{user_id}/chats/{chat_id}/model")
async def update_chat_model(
    user_id: str,
    chat_id: str,
    request: UpdateChatModelRequest,
    current_user=Depends(get_current_user),
):
    """Set the LLM model for a chat and live-swap the active session if present."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )

    try:
        return await set_chat_model_impl(user_id, chat_id, request.model)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def set_chat_learning_impl(
    user_id: str, chat_id: str, enabled: bool
) -> Dict[str, Any]:
    """Turn learning from a chat on/off. Owner only (anyone else gets a 404).

    Turning it off does not delete what was already learned; the compiler just
    extracts nothing more from this chat.
    """
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    updated = await chat_service.set_chat_learning(chat_id, enabled)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")
    await emit_resource_event("chat", "updated", id=chat_id, user_id=user_id)
    return {"chat_id": chat_id, "learning_enabled": bool(enabled)}


@router.patch("/{user_id}/chats/{chat_id}/learning")
async def update_chat_learning(
    user_id: str,
    chat_id: str,
    request: UpdateChatLearningRequest,
    current_user=Depends(get_current_user),
):
    """Set the chat's "Don't learn from this chat" flag (``enabled`` False = off)."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )
    try:
        return await set_chat_learning_impl(user_id, chat_id, request.enabled)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def set_chat_speaker_impl(
    user_id: str, chat_id: str, speaker: Optional[str], current_user: Any = None
) -> Dict[str, Any]:
    """Name who is talking when it is not the owner (None/empty clears it).
    Owner only (anyone else gets a 404)."""
    from knowledge_graph.schema import check_chat_speaker

    owner_names = [
        getattr(current_user, attr, None)
        for attr in ("username", "display_name", "full_name", "name")
    ]
    try:
        speaker = check_chat_speaker(speaker, owner_names)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    updated = await chat_service.set_chat_speaker(chat_id, speaker)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")
    await emit_resource_event("chat", "updated", id=chat_id, user_id=user_id)
    return {"chat_id": chat_id, "speaker": speaker}


@router.patch("/{user_id}/chats/{chat_id}/speaker")
async def update_chat_speaker(
    user_id: str,
    chat_id: str,
    request: UpdateChatSpeakerRequest,
    current_user=Depends(get_current_user),
):
    """Set or clear who is talking in this chat when it is not the account owner."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )
    try:
        return await set_chat_speaker_impl(
            user_id, chat_id, request.speaker, current_user
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def set_chat_read_impl(user_id: str, chat_id: str, unread: bool) -> Dict[str, Any]:
    """Mark a chat read (or unread again). Owner only (anyone else gets a 404)."""
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    # Strict: a chat with no recorded owner is not anyone's to change.
    if not await chat_service.user_owns_chat(chat_id, user_id, strict=True):
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")
    updated = await chat_service.mark_chat_read(chat_id, unread=unread)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")
    await emit_resource_event("chat_list", "updated", user_id=user_id)
    return {"chat_id": chat_id, "read": not unread}


@router.post("/{user_id}/chats/{chat_id}/read")
async def mark_chat_read(
    user_id: str, chat_id: str, current_user=Depends(get_current_user)
):
    """The user viewed the chat: ``last_read_at`` = now (idempotent)."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )
    try:
        return await set_chat_read_impl(user_id, chat_id, unread=False)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.delete("/{user_id}/chats/{chat_id}/read")
async def mark_chat_unread(
    user_id: str, chat_id: str, current_user=Depends(get_current_user)
):
    """"Mark as unread": ``last_read_at`` goes just before the newest assistant message."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )
    try:
        return await set_chat_read_impl(user_id, chat_id, unread=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def rename_chat_impl(user_id: str, chat_id: str, chat_name: str) -> Dict[str, Any]:
    """Rename a chat of ``user_id`` (REST and MCP tool)."""
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    updated_chat = await chat_service.rename_chat(chat_id, chat_name)

    if not updated_chat:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    await emit_resource_event("chat", "updated", id=chat_id, user_id=user_id)
    return {
        "chat_id": chat_id,
        "chat_name": chat_name,
        "updated_at": (
            updated_chat.updated_at.isoformat() if updated_chat.updated_at else None
        ),
    }


@router.put("/{user_id}/chats/{chat_id}")
async def update_chat_name(
    user_id: str,
    chat_id: str,
    request: UpdateChatNameRequest,
    current_user=Depends(get_current_user),
):
    """Updates the name of a specific chat."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own chats",
        )

    try:
        return await rename_chat_impl(user_id, chat_id, request.chat_name)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def _purge_deleted_chat(chat_id: str, user_id: Optional[str] = None) -> None:
    """Best-effort removal of a deleted chat's checkpoints; never raises."""
    try:
        from knowledge_graph.retention import purge_chat

        await purge_chat(chat_id, user_id)
    except Exception:
        logger.warning("Post-delete purge failed for chat %s", chat_id, exc_info=True)


UPLOADS_DIR = "uploads"


def _remove_uploaded_files(storage_paths: List[str]) -> None:
    """Best-effort removal of deleted File nodes' uploads; never raises.

    Only a bare file name inside ``uploads/`` is ever removed (the same rule the thumbnail
    route applies); anything else is skipped and logged. A missing file is fine.
    """
    for storage_path in storage_paths or []:
        try:
            if not isinstance(storage_path, str):
                continue
            filename = os.path.basename(storage_path)
            directory = os.path.dirname(storage_path)
            if (
                not filename
                or "\\" in storage_path
                or "\x00" in storage_path
                or filename in (".", "..")
                or os.path.normpath(directory or ".") not in (".", UPLOADS_DIR)
            ):
                logger.warning("Skipping unsafe upload path %r", storage_path)
                continue
            try:
                os.remove(os.path.join(UPLOADS_DIR, filename))
            except FileNotFoundError:
                pass
        except Exception:
            logger.warning("Failed to remove upload %r", storage_path, exc_info=True)


async def _cancel_chat_turn(user_id: str, chat_id: str) -> None:
    """Cancel the chat's running turn (reason: the chat was deleted) and wait for it; never raises."""
    try:
        cm = await _get_connection_manager()
        if cm is not None:
            await cm.turn_runner.cancel_turn(user_id, chat_id, "chat_deleted", wait=True)
    except Exception:
        logger.warning("Could not cancel the turn of chat %s before deleting it", chat_id, exc_info=True)


async def _evict_deleted_chat(user_id: str, chat_id: str) -> None:
    """Drop the in-memory bot of a deleted chat; never raises."""
    try:
        cm = await _get_connection_manager()
        if cm is not None:
            await cm.evict_chat(user_id, chat_id)
    except Exception:
        logger.warning("Post-delete eviction failed for chat %s", chat_id, exc_info=True)


async def delete_chat_impl(user_id: str, chat_id: str) -> Dict[str, Any]:
    """Permanently delete a chat of ``user_id`` (REST and MCP tool)."""
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    # A turn still running in the chat ends first and leaves no note in the checkpoint
    # that is about to be purged.
    await _cancel_chat_turn(user_id, chat_id)
    # None means "no such chat"; a database error propagates and becomes a 500.
    deleted_files = await chat_service.delete_chat(chat_id)

    if deleted_files is None:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    _remove_uploaded_files(deleted_files)
    await _purge_deleted_chat(chat_id, user_id)
    await _evict_deleted_chat(user_id, chat_id)
    await emit_resource_event("chat", "deleted", id=chat_id, user_id=user_id)
    return {"message": "Chat deleted successfully", "chat_id": chat_id}


@router.delete("/{user_id}/chats/{chat_id}")
async def delete_chat(
    user_id: str, chat_id: str, current_user=Depends(get_current_user)
):
    """Permanently deletes a chat and all its messages."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only delete your own chats",
        )

    try:
        return await delete_chat_impl(user_id, chat_id)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def archive_chat_impl(user_id: str, chat_id: str) -> Dict[str, Any]:
    """Archive a chat of ``user_id`` (REST and MCP tool)."""
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    archived_chat = await chat_service.archive_chat(chat_id)

    if not archived_chat:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    await emit_resource_event("chat", "archived", id=chat_id, user_id=user_id)
    return {
        "message": "Chat archived successfully",
        "chat_id": chat_id,
        "archived_at": (
            archived_chat.properties.get("archived_at")
            if archived_chat.properties
            else None
        ),
    }


@router.post("/{user_id}/chats/{chat_id}/archive")
async def archive_chat(
    user_id: str, chat_id: str, current_user=Depends(get_current_user)
):
    """Archives a chat (soft delete - hides from main list but preserves data)."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only archive your own chats",
        )

    try:
        return await archive_chat_impl(user_id, chat_id)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


async def unarchive_chat_impl(user_id: str, chat_id: str) -> Dict[str, Any]:
    """Unarchive a chat of ``user_id`` (REST and MCP tool)."""
    repository = await _ensure_db()
    chat_service = ChatService(repository)
    await _require_chat_owner(chat_service, chat_id, user_id)
    unarchived_chat = await chat_service.unarchive_chat(chat_id)

    if not unarchived_chat:
        raise HTTPException(status_code=404, detail=f"Chat '{chat_id}' not found")

    await emit_resource_event("chat", "unarchived", id=chat_id, user_id=user_id)
    return {
        "message": "Chat unarchived successfully",
        "chat_id": chat_id,
        "updated_at": (
            unarchived_chat.updated_at.isoformat()
            if unarchived_chat.updated_at
            else None
        ),
    }


@router.post("/{user_id}/chats/{chat_id}/unarchive")
async def unarchive_chat(
    user_id: str, chat_id: str, current_user=Depends(get_current_user)
):
    """Unarchives a chat (restores from archived state)."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only unarchive your own chats",
        )

    try:
        return await unarchive_chat_impl(user_id, chat_id)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


# ---------------------------------------------------------------------------
# User MCP extras (remote servers only; system catalog is read-only)
# ---------------------------------------------------------------------------


async def _load_extras(user_service: UserService, user_id: str) -> List[Dict[str, Any]]:
    extras = await user_service.get_user_preference(user_id, "mcp.extra", [])
    return extras if isinstance(extras, list) else []


_BUILTIN_TOOLS_CACHE: Optional[List[Dict[str, str]]] = None


def _builtin_tools() -> List[Dict[str, str]]:
    """Sparky's own (non-MCP) agent tools: in-process memory/document/schedule tools plus
    the stock Deep Agents ones, taken from the live tool objects. Cached per process."""
    global _BUILTIN_TOOLS_CACHE
    if _BUILTIN_TOOLS_CACHE is not None:
        return _BUILTIN_TOOLS_CACHE
    found: Dict[str, str] = {}
    try:
        from knowledge_graph.recall import build_memory_tools
        from services.schedule_tools import build_schedule_tools

        for tool in [*build_memory_tools(), *build_schedule_tools()]:
            found[tool.name] = tool.description
    except Exception as e:  # pragma: no cover - listing must never break the page
        logger.warning("Could not list in-process tools: %s", e)
    try:
        from sparky import agent_runtime as rt
        from sparky.self_sheet import _build_stock_tools

        mode = rt.agent_backend_mode()
        for name, desc in _build_stock_tools(mode).items():
            found.setdefault(name, desc)
    except Exception as e:  # pragma: no cover
        logger.warning("Could not list stock tools: %s", e)
    result = [
        {"name": n, "description": short_tool_description(d)}
        for n, d in sorted(found.items())
    ]
    if result:
        _BUILTIN_TOOLS_CACHE = result
    return result


def _with_status(entries: List[Dict[str, Any]], statuses: Dict[str, Any]) -> None:
    """Add ``status`` / ``error`` / ``tools`` to every server entry (in place)."""
    for entry in entries:
        st = statuses.get(entry.get("name")) if isinstance(statuses, dict) else None
        if isinstance(st, dict) and st.get("status") in ("connected", "failed"):
            entry["status"] = st["status"]
            entry["error"] = st.get("error")
            entry["tools"] = list(st.get("tools") or []) if st["status"] == "connected" else []
        else:
            entry["status"] = "not_loaded"
            entry["error"] = None
            entry["tools"] = []


async def list_user_mcp_servers_impl(user_id: str) -> Dict[str, Any]:
    """System (read-only) and personal remote MCP servers, secrets masked.

    Each server also carries ``status`` (connected / failed / not_loaded), ``error`` and
    ``tools`` from this user's current toolchain; never triggers a load. ``builtin_tools``
    lists Sparky's own native tools.
    """
    repository = await _ensure_db()
    extras = await _load_extras(UserService(repository), user_id)
    system = list_system_servers_readonly()
    extra = mask_extra_servers(extras)

    statuses: Dict[str, Any] = {}
    try:
        cm = await _get_connection_manager()
        toolchain = (getattr(cm, "langchain_toolchains", None) or {}).get(user_id)
        statuses = getattr(toolchain, "server_status", None) or {}
    except Exception as e:  # pragma: no cover
        logger.warning("Could not read MCP status for %s: %s", user_id, e)
    _with_status(system, statuses)
    _with_status(extra, statuses)

    # servers shared by the user's teams: read-only here, secrets masked (managed under Teams)
    team: List[Dict[str, Any]] = []
    try:
        from services import team_mcp

        team = await team_mcp.listing_for_user(user_id)
    except Exception as e:  # pragma: no cover
        logger.warning("Could not list team MCP servers for %s: %s", user_id, e)
    _with_status(team, statuses)

    return {
        "success": True,
        "system": system,
        "extra": extra,
        "team": team,
        "builtin_tools": _builtin_tools(),
    }


async def test_user_mcp_server_impl(
    user_id: str, definition_in: Dict[str, Any]
) -> Dict[str, Any]:
    """Try a remote MCP definition without saving it (same validation as create)."""
    server_name = definition_in.get("server_name")
    existing = None
    if server_name:
        repository = await _ensure_db()
        servers = extras_list_to_map(
            await _load_extras(UserService(repository), user_id)
        )
        existing = servers.get(server_name)
        if existing is None:
            raise HTTPException(
                status_code=404, detail=f"Server '{server_name}' not found"
            )
    try:
        definition = normalize_remote_definition(
            {
                k: v
                for k, v in definition_in.items()
                if k not in ("name", "server_name") and v is not None
            },
            existing=existing,
        )
        definition["url"] = await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    return await probe_remote_server(server_name or "test", definition, timeout_s=10.0)


async def create_user_mcp_server_impl(
    user_id: str, definition_in: Dict[str, Any]
) -> Dict[str, Any]:
    """Add a personal remote MCP server (``definition_in`` includes ``name``)."""
    name = (definition_in.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Server name is required")
    from services.team_mcp import TEAM_PREFIX, is_team_server

    if is_team_server(name):
        raise HTTPException(
            status_code=400, detail=f"Names starting with '{TEAM_PREFIX}' are reserved for team servers"
        )
    if name in system_server_names():
        raise HTTPException(
            status_code=403,
            detail=f"'{name}' is a system server and cannot be overridden",
        )

    repository = await _ensure_db()
    user_service = UserService(repository)
    servers = extras_list_to_map(await _load_extras(user_service, user_id))
    if name in servers:
        raise HTTPException(status_code=409, detail=f"Server '{name}' already exists")

    try:
        definition = normalize_remote_definition(
            {k: v for k, v in definition_in.items() if k != "name" and v is not None}
        )
        definition["url"] = await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    servers[name] = definition
    await user_service.set_user_preference(
        user_id, "mcp.extra", map_to_extras_list(servers)
    )

    await emit_resource_event("mcp_server", "created", id=name, user_id=user_id)
    cm = await _get_connection_manager()
    tool_count, reload_error = await cm.reload_tools_for_user(user_id)

    return {
        "success": True,
        "server": mask_extra_servers([{"name": name, **definition}])[0],
        "tools_loaded": tool_count,
        "reload_error": reload_error,
    }


async def update_user_mcp_server_impl(
    user_id: str, server_name: str, definition_in: Dict[str, Any]
) -> Dict[str, Any]:
    """Update a personal remote MCP server.

    Token semantics: ``bearerToken`` omitted or masked (``***...``) keeps the saved token
    (when the url's origin is unchanged); ``""`` removes it; any other value replaces it.
    """
    if server_name in system_server_names():
        raise HTTPException(
            status_code=403,
            detail="System MCP servers cannot be modified by users",
        )

    repository = await _ensure_db()
    user_service = UserService(repository)
    servers = extras_list_to_map(await _load_extras(user_service, user_id))
    if server_name not in servers:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")

    try:
        definition = normalize_remote_definition(
            {k: v for k, v in definition_in.items() if k != "name" and v is not None},
            existing=servers[server_name],
        )
        definition["url"] = await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    servers[server_name] = definition
    await user_service.set_user_preference(
        user_id, "mcp.extra", map_to_extras_list(servers)
    )

    await emit_resource_event("mcp_server", "updated", id=server_name, user_id=user_id)
    cm = await _get_connection_manager()
    tool_count, reload_error = await cm.reload_tools_for_user(user_id)

    return {
        "success": True,
        "server": mask_extra_servers([{"name": server_name, **definition}])[0],
        "tools_loaded": tool_count,
        "reload_error": reload_error,
    }


async def delete_user_mcp_server_impl(user_id: str, server_name: str) -> Dict[str, Any]:
    """Remove a personal remote MCP server."""
    if server_name in system_server_names():
        raise HTTPException(
            status_code=403,
            detail="System MCP servers cannot be deleted by users",
        )

    repository = await _ensure_db()
    user_service = UserService(repository)
    servers = extras_list_to_map(await _load_extras(user_service, user_id))
    if server_name not in servers:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")

    del servers[server_name]
    await user_service.set_user_preference(
        user_id, "mcp.extra", map_to_extras_list(servers)
    )

    await emit_resource_event("mcp_server", "deleted", id=server_name, user_id=user_id)
    cm = await _get_connection_manager()
    tool_count, reload_error = await cm.reload_tools_for_user(user_id)

    return {
        "success": True,
        "deleted": server_name,
        "tools_loaded": tool_count,
        "reload_error": reload_error,
    }


async def reload_user_mcp_impl(user_id: str) -> Dict[str, Any]:
    """Reload this user's toolchain only (system + personal extras)."""
    cm = await _get_connection_manager()
    tool_count, reload_error = await cm.reload_tools_for_user(user_id)
    if reload_error:
        raise HTTPException(status_code=500, detail=reload_error)
    await emit_resource_event("mcp_server", "reloaded", user_id=user_id)
    await emit_resource_event("tool_cache", "reloaded", user_id=user_id)
    return {"success": True, "tools_loaded": tool_count}


@router.get("/{user_id}/mcp/servers")
async def list_user_mcp_servers(
    user_id: str, current_user=Depends(get_current_user)
) -> Dict[str, Any]:
    """List system (read-only) and personal remote MCP servers."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own MCP servers",
        )
    return await list_user_mcp_servers_impl(user_id)


@router.post("/{user_id}/mcp/test")
async def test_user_mcp_server(
    user_id: str,
    body: TestMCPServerRequest,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """Connect to a remote MCP server definition, list its tools and close (nothing saved).

    ``bearerToken`` omitted or masked with ``server_name`` set reuses that saved server's
    token. Connection outcomes are always 200 ``{ok, tools, error}``; invalid definitions
    are 422.
    """
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only manage your own MCP servers",
        )
    return await test_user_mcp_server_impl(user_id, body.model_dump(exclude_none=True))


@router.post("/{user_id}/mcp/servers", status_code=201)
async def create_user_mcp_server(
    user_id: str,
    body: UserMCPServerDefinition,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """Add a personal remote MCP server."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only manage your own MCP servers",
        )
    return await create_user_mcp_server_impl(user_id, body.model_dump(exclude_none=True))


@router.put("/{user_id}/mcp/servers/{server_name}")
async def update_user_mcp_server(
    user_id: str,
    server_name: str,
    body: UserMCPServerDefinition,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """Update a personal remote MCP server."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only manage your own MCP servers",
        )
    return await update_user_mcp_server_impl(
        user_id, server_name, body.model_dump(exclude_none=True)
    )


@router.delete("/{user_id}/mcp/servers/{server_name}")
async def delete_user_mcp_server(
    user_id: str,
    server_name: str,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """Remove a personal remote MCP server."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only manage your own MCP servers",
        )
    return await delete_user_mcp_server_impl(user_id, server_name)


@router.post("/{user_id}/mcp/reload")
async def reload_user_mcp(
    user_id: str, current_user=Depends(get_current_user)
) -> Dict[str, Any]:
    """Reload this user's toolchain only (system + personal extras)."""
    if current_user.id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only reload your own tools",
        )
    return await reload_user_mcp_impl(user_id)
