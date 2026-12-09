"""Delete the per-chat and per-user state that outlives a deleted chat or user.

Deleting a chat/user in the API removes database rows, but conversation state
also lives in LangGraph checkpoints (``thread_id`` = chat id, plus worker task
threads ``"<chat_id>:task:<task_id>"``), in compile bookkeeping in Redis, and,
for users, in their persona knowledge and self-model. ``purge_chat`` and ``purge_user`` clear
those. Every step is best-effort: failures are logged and the remaining steps
still run, so a purge problem can never turn a successful delete into an error.

KNOWN LIMITATION: shared, *cited* domain knowledge that was compiled from a
deleted chat is NOT removed. Those nodes are merged across conversations and
users and are de-identified by design (sanitised, general facts only), so there
is no per-chat or per-user record to delete; its provenance only keeps thread
ids. Per-user *persona* knowledge and the user's PRIVATE conversation-derived
domain nodes (``user_id`` set) are deleted by ``purge_user``; a chat purge also
removes the private nodes learned only from that chat.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional

from knowledge_graph.compiler import (
    COMPILE_CURSOR_CP_KEY_PREFIX,
    COMPILE_CURSOR_KEY_PREFIX,
    COMPILE_LOCK_KEY_PREFIX,
    COMPILE_TURNS_KEY_PREFIX,
    PERSONA_CACHE_KEY_PREFIX,
)
from knowledge_graph.self_model import self_cache_key

from commands.idle_compile import ATTEMPTS_KEY_PREFIX

logger = logging.getLogger(__name__)

TASK_THREAD_INFIX = ":task:"

_CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


def _postgres_configured() -> bool:
    from sparky.checkpointing import is_postgres_configured

    return is_postgres_configured()


async def _task_thread_ids(checkpointer: Any, chat_id: str) -> List[str]:
    """Thread ids of worker task runs inside ``chat_id`` (from the real tables)."""
    prefix = f"{chat_id}{TASK_THREAD_INFIX}"
    union = " UNION ".join(
        f"SELECT thread_id FROM {t} WHERE starts_with(thread_id, %s)"
        for t in _CHECKPOINT_TABLES
    )
    async with checkpointer.conn.connection() as conn:
        cur = await conn.execute(union, (prefix,) * len(_CHECKPOINT_TABLES))
        rows = await cur.fetchall()
    return sorted(
        {(r["thread_id"] if isinstance(r, dict) else r[0]) for r in rows or []}
    )


async def _delete_redis_keys(keys: Iterable[str]) -> int:
    keys = list(keys)
    if not keys:
        return 0
    from commands.bus_config import get_redis_client

    client = get_redis_client()
    return int(await asyncio.to_thread(client.delete, *keys) or 0)


async def purge_chat(chat_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
    """Remove a chat's checkpoints (main + task threads) and compile keys.

    With ``user_id`` (the chat's owner), a purge that removed knowledge also tells
    that user's tabs (one ``knowledge/deleted`` event).
    """
    result: Dict[str, Any] = {
        "threads_deleted": 0,
        "redis_keys_deleted": 0,
        "errors": 0,
    }
    if not chat_id:
        return result
    chat_id = str(chat_id)
    threads: List[str] = [chat_id]

    if _postgres_configured():
        checkpointer = None
        try:
            from sparky.checkpointing import ensure_checkpointer_ready

            checkpointer = await ensure_checkpointer_ready()
        except Exception:
            logger.warning(
                "Checkpoint purge unavailable for %s", chat_id, exc_info=True
            )
            result["errors"] += 1
        if checkpointer is not None:
            try:
                threads.extend(await _task_thread_ids(checkpointer, chat_id))
            except Exception:
                logger.warning(
                    "Could not list task threads of chat %s", chat_id, exc_info=True
                )
                result["errors"] += 1
            for thread_id in threads:
                try:
                    await checkpointer.adelete_thread(thread_id)
                    result["threads_deleted"] += 1
                except Exception:
                    logger.warning(
                        "Could not delete checkpoint thread %s",
                        thread_id,
                        exc_info=True,
                    )
                    result["errors"] += 1

    # The chat's own episode summary goes with it (the persona facts learned from
    # it are separate memory and stay, like in other assistants). Notes about
    # OTHER people learned only from this chat are removed with it.
    result["episodes_deleted"] = 0
    result["third_party_notes_deleted"] = 0
    result["conversation_notes_deleted"] = 0
    result["findings_deleted"] = 0
    result["grounding_deleted"] = 0
    result["generated_documents_deleted"] = 0
    result["chat_uploads_deleted"] = 0
    result["chat_passages_deleted"] = 0
    if _postgres_configured():
        try:
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            kg = KGStore(db_manager)
            result["episodes_deleted"] = await kg.delete_episodes_for_thread(chat_id)
            # Private notes about other people have no anchor edge and are not
            # the user's own facts: they go with the chat that produced them
            # (only when no other chat also cites them).
            result["third_party_notes_deleted"] = (
                await kg.delete_third_party_for_threads(threads)
            )
            # Private conversation-derived domain notes follow the same rule.
            result["conversation_notes_deleted"] = (
                await kg.delete_conversation_for_threads(threads)
            )
            # Findings saved in this chat (tool-derived, private) go with it too.
            result["findings_deleted"] = (
                await kg.delete_findings_for_threads(user_id, threads) if user_id else 0
            )
            if user_id and (
                result["third_party_notes_deleted"]
                or result["conversation_notes_deleted"]
                or result["findings_deleted"]
            ):
                await kg.prune_orphan_entities(user_id)  # nothing is about them now
            if (
                result["episodes_deleted"]
                or result["third_party_notes_deleted"]
                or result["conversation_notes_deleted"]
                or result["findings_deleted"]
            ):
                from knowledge_graph.brain import invalidate_brain_cache

                await asyncio.to_thread(invalidate_brain_cache)
                if user_id:
                    from events.resource_events import emit_resource_event

                    await emit_resource_event("knowledge", "deleted", user_id=user_id)
        except Exception:
            logger.warning(
                "Could not delete episode of chat %s", chat_id, exc_info=True
            )
            result["errors"] += 1
    if _postgres_configured():
        # Own try block: an earlier failure must not skip the document purge.
        try:
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            kg = KGStore(db_manager)
            # Documents Sparky wrote in this chat and the user never reviewed go with it
            # (reviewed ones are the user's now and stay), with their original files.
            # The passages of the chat that search_chats reads go with it.
            result["chat_passages_deleted"] = await kg.delete_chat_passages(chat_id)
            gone_docs = await kg.delete_generated_documents_for_chat(chat_id)
            result["generated_documents_deleted"] = len(gone_docs)
            # Files attached in this chat and not kept go too, unless another chat attached
            # the same file (then only this chat is dropped from it).
            uploads = await kg.delete_chat_uploads_for_chat(chat_id)
            result["chat_uploads_deleted"] = len(uploads)
            gone_docs = list(gone_docs) + uploads
            if gone_docs:
                from knowledge_graph import document_files

                for d in gone_docs:
                    await asyncio.to_thread(
                        document_files.delete_original, d["user_id"], d["doc_hash"] or ""
                    )
            if uploads:
                # their history link nodes (File nodes sharing the document id)
                from database.repository import KnowledgeRepository
                from knowledge_graph.attachments import delete_stubs

                await delete_stubs(KnowledgeRepository(db_manager), [d["id"] for d in uploads])
        except Exception:
            logger.warning("Could not delete documents of chat %s", chat_id, exc_info=True)
            result["errors"] += 1
    if _postgres_configured():
        try:
            # The runtime's per-turn grounding rows of this chat go with it.
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            result["grounding_deleted"] = await KGStore(db_manager).delete_grounding_for_chat(
                chat_id
            )
        except Exception:
            logger.warning("Could not delete grounding rows of chat %s", chat_id, exc_info=True)
            result["errors"] += 1
    try:
        from commands import idle_compile
        from commands.bus_config import get_redis_client

        await asyncio.to_thread(idle_compile.clear, get_redis_client(), *threads)
    except Exception:
        logger.warning("Could not clear idle marker of chat %s", chat_id, exc_info=True)
        result["errors"] += 1

    keys = [
        f"{prefix}{thread_id}"
        for thread_id in threads
        for prefix in (
            COMPILE_CURSOR_KEY_PREFIX,
            COMPILE_CURSOR_CP_KEY_PREFIX,
            COMPILE_TURNS_KEY_PREFIX,
            COMPILE_LOCK_KEY_PREFIX,
            ATTEMPTS_KEY_PREFIX,
        )
    ]
    try:
        result["redis_keys_deleted"] = await _delete_redis_keys(keys)
    except Exception:
        logger.warning(
            "Could not delete compile keys of chat %s", chat_id, exc_info=True
        )
        result["errors"] += 1
    return result


async def purge_user(user_id: str, chat_ids: Iterable[str]) -> Dict[str, Any]:
    """Purge each of the user's chats, their persona knowledge and cache key."""
    result: Dict[str, Any] = {
        "chats_purged": 0,
        "threads_deleted": 0,
        "redis_keys_deleted": 0,
        "persona_nodes_deleted": 0,
        "conversation_nodes_deleted": 0,
        "document_nodes_deleted": 0,
        "document_files_deleted": 0,
        "document_collections_deleted": 0,
        "self_nodes_deleted": 0,
        "errors": 0,
    }
    if not user_id:
        return result
    for chat_id in chat_ids or []:
        try:
            sub = await purge_chat(chat_id)  # one event for the whole user below
        except Exception:
            logger.warning("Purge of chat %s failed", chat_id, exc_info=True)
            result["errors"] += 1
            continue
        result["chats_purged"] += 1
        result["threads_deleted"] += sub["threads_deleted"]
        result["redis_keys_deleted"] += sub["redis_keys_deleted"]
        result["errors"] += sub["errors"]

    if _postgres_configured():
        try:
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            kg = KGStore(db_manager)
            result["persona_nodes_deleted"] = await kg.delete_persona(user_id)
            result["conversation_nodes_deleted"] = (
                await kg.delete_conversation_knowledge(user_id)
            )
            stub_ids = await kg.chat_upload_ids_for_user(user_id)
            if stub_ids:
                from database.repository import KnowledgeRepository
                from knowledge_graph.attachments import delete_stubs

                await delete_stubs(KnowledgeRepository(db_manager), stub_ids)
            # what they shared with a team stays with the team (rows and original files)
            team_hashes = await kg.team_doc_hashes_for_user(user_id)
            result["document_nodes_deleted"] = await kg.delete_documents_for_user(user_id)
            result["chat_passages_deleted"] = await kg.delete_chat_passages_for_user(user_id)
            result["document_collections_deleted"] = await kg.delete_collections_for_user(user_id)
            from knowledge_graph import document_files

            result["document_files_deleted"] = await asyncio.to_thread(
                document_files.delete_user_files, user_id, team_hashes
            )
        except Exception:
            logger.warning("Could not delete persona of %s", user_id, exc_info=True)
            result["errors"] += 1
        try:
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            result["self_nodes_deleted"] = await KGStore(db_manager).delete_self(user_id)
        except Exception:
            logger.warning("Could not delete self-model of %s", user_id, exc_info=True)
            result["errors"] += 1
        try:
            from database.database import get_database_manager
            from knowledge_graph.store import KGStore

            db_manager = get_database_manager()
            if db_manager.engine is None:
                await db_manager.connect()
            await KGStore(db_manager).delete_grounding_for_user(user_id)
        except Exception:
            logger.warning("Could not delete grounding rows of %s", user_id, exc_info=True)
            result["errors"] += 1

    try:
        result["redis_keys_deleted"] += await _delete_redis_keys(
            [f"{PERSONA_CACHE_KEY_PREFIX}{user_id}", self_cache_key(user_id)]
        )
    except Exception:
        logger.warning("Could not delete persona cache of %s", user_id, exc_info=True)
        result["errors"] += 1
    try:
        from knowledge_graph.brain import invalidate_brain_cache

        await asyncio.to_thread(invalidate_brain_cache, user_id)
        from events.resource_events import emit_resource_event

        await emit_resource_event("knowledge", "deleted", user_id=user_id)
    except Exception:
        logger.warning("Could not invalidate brain cache of %s", user_id, exc_info=True)
    return result
