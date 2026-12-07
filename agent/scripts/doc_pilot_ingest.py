"""Document pilot: ingest local files for one user, straight into the database (no HTTP).

Usage (inside the server container, where the database and embedding settings exist):

    python scripts/doc_pilot_ingest.py --user-id <USER_ID> [--collection NAME] path/to/a.pdf path/to/b.md ...

Uses the same ``ingest_document`` as ``POST /api/documents``: the same file (same bytes)
is skipped as ``unchanged``. Prints one line per file: status, chunks, characters, id.
Also keeps the original files (``SPARKY_DOCUMENT_STORE_DIR``). Honours ``SPARKY_DB_URL`` and
``SPARKY_DOCUMENTS_MAX``. ``--collection NAME`` files the documents in that collection.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--user-id", required=True)
    ap.add_argument("--collection", help="file the documents in this collection (created if missing)")
    ap.add_argument("files", nargs="+")
    args = ap.parse_args(argv)

    from database.database import DatabaseManager
    from database.embeddings import EmbeddingManager

    from knowledge_graph import documents as docs
    from knowledge_graph.store import KGStore

    manager = DatabaseManager(db_url=os.getenv("SPARKY_DB_URL"))
    await manager.connect()
    store = KGStore(manager)
    embed = EmbeddingManager.get_instance().embed_batch
    failures = 0
    collection_id = None
    try:
        if args.collection:
            collection_id = str((await store.get_or_create_collection(args.user_id, args.collection.strip()))["id"])
        for path in args.files:
            try:
                data = Path(path).read_bytes()
                r = await docs.ingest_document(
                    args.user_id, Path(path).name, data, store=store, embed_batch=embed,
                    collection_id=collection_id,
                )
                print(f"{r.status:9} {r.chunks:5} chunks {r.chars:8} chars  {r.doc_id}  {path}")
                failures += r.status == "full"
            except Exception as e:  # one bad file does not stop the rest
                failures += 1
                print(f"error     {path}: {type(e).__name__}: {e}")
    finally:
        await manager.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
