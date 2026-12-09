"""``sparky documents``: maintenance of stored documents."""

import asyncio
from typing import Optional

import typer

documents = typer.Typer(name="documents", help="Stored documents", no_args_is_help=True)


def _line(r: dict) -> str:
    name = r["filename"] or str(r["doc_id"])
    if r["status"] in ("reextracted", "dry_run"):
        tag = " (dry run)" if r["status"] == "dry_run" else ""
        return f"{name}: {r['old_chunks']} -> {r['new_chunks']} passages{tag}"
    return f"{name}: {r['status']} ({r['reason']})"


@documents.command("reextract")
def reextract(
    user: Optional[str] = typer.Option(None, "--user", help="Only this user id"),
    ext: Optional[str] = typer.Option(None, "--ext", help="Only this extension, e.g. .pdf"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Parse and count, write nothing"),
):
    """Rebuild the passages of stored documents from their original files.

    The document id stays, so collections, team sharing and Brain links are kept.
    """
    from database.database import get_database_manager
    from database.embeddings import EmbeddingManager
    from knowledge_graph.document_reextract import reextract_all
    from knowledge_graph.store import KGStore

    def embed(texts):
        return EmbeddingManager.get_instance().embed_batch(texts)

    async def run():
        db_manager = get_database_manager()
        await db_manager.connect()
        try:
            return await reextract_all(
                KGStore(db_manager), user_id=user, ext=ext, embed_batch=embed,
                dry_run=dry_run, on_result=lambda r: typer.echo(_line(r)),
            )
        finally:
            await db_manager.close()

    results = asyncio.run(run())
    done = sum(1 for r in results if r["status"] in ("reextracted", "dry_run"))
    failed = sum(1 for r in results if r["status"] == "failed")
    typer.echo(f"{done} document(s) {'would be ' if dry_run else ''}re-extracted, "
               f"{len(results) - done - failed} skipped, {failed} failed")
    if failed:
        raise typer.Exit(1)
