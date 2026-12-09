"""``sparky chats``: maintenance of the passage index behind ``search_chats``."""

import asyncio
from typing import Optional

import typer

chats = typer.Typer(name="chats", help="Past-chat index", no_args_is_help=True)


def _line(r: dict) -> str:
    name = r["name"] or r["chat_id"]
    if r["status"] in ("indexed", "dry_run"):
        tag = " (dry run)" if r["status"] == "dry_run" else ""
        return f"{name}: {r['turns']} turns, {r['passages']} passages{tag}"
    return f"{name}: {r['status']} ({r['reason']})"


@chats.command("reindex")
def reindex(
    user: Optional[str] = typer.Option(None, "--user", help="Only this user id"),
    chat: Optional[str] = typer.Option(None, "--chat", help="Only this chat id"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Count passages, write nothing"),
):
    """Rebuild the passages search_chats reads from the stored chats.

    New turns are indexed when a chat is compiled; run this to backfill older chats or
    after changing the embedding model. Delegate chats and chats with learning off are skipped.
    """
    from database.database import get_database_manager
    from database.embeddings import EmbeddingManager
    from knowledge_graph.chat_index import reindex_all
    from knowledge_graph.store import KGStore

    def embed(texts):
        return EmbeddingManager.get_instance().embed_batch(texts)

    async def run():
        db_manager = get_database_manager()
        await db_manager.connect()
        try:
            return await reindex_all(
                KGStore(db_manager), embed_batch=embed, user_id=user, chat_id=chat,
                dry_run=dry_run, on_result=lambda r: typer.echo(_line(r)),
            )
        finally:
            await db_manager.close()

    results = asyncio.run(run())
    done = sum(1 for r in results if r["status"] in ("indexed", "dry_run"))
    failed = sum(1 for r in results if r["status"] == "failed")
    typer.echo(
        f"{done} chat(s) {'would be ' if dry_run else ''}indexed, "
        f"{len(results) - done - failed} skipped, {failed} failed"
    )
    if failed:
        raise typer.Exit(1)
