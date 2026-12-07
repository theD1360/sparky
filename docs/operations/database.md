# Database, migrations and backups

This page explains what is stored in PostgreSQL and Redis, how to run and inspect migrations, and how to back up and restore the data.

## What is stored where

| Store | Holds | Loss means |
|-------|-------|------------|
| PostgreSQL `sparky_db` | Accounts, chats and messages, scheduled tasks and runs, uploaded file records, the knowledge graph (`kg_nodes`, `kg_edges`), your documents and their passages (also `kg_nodes`, private to you), document collections (`document_collections`), OAuth clients and tokens, the MCP audit log, and the chat checkpoints (the agent's saved state). | Everything. Back it up. |
| Redis | The command queue, caches (persona, self-model, Brain map), compile bookkeeping, pending approvals, run records. | Queued work and caches. Pending agent tasks are re-dispatched from PostgreSQL. Nothing durable is lost. |
| `agent/uploads/documents/` on the server's disk | The original files of uploaded documents and chat attachments, one folder per user (`SPARKY_DOCUMENT_STORE_DIR`). | The "open original" download. Search still works, because the text, passages and embeddings are in PostgreSQL. |
| `agent/uploads/` on the server's disk | Files attached to chats before documents existed (`file:` ids). | Those attachments. |
| OmniRoute volume | Provider connections and API keys of OmniRoute. | You reconnect your providers. |

The knowledge graph needs the `vector` extension (pgvector). The `pgvector/pgvector:pg16` image and `agent/scripts/init-sparky-db.sql` set it up on the first start of an empty volume.

## Migrations

Schema changes are Alembic migrations. The server and worker do not run them. Run them yourself:

```bash
docker compose exec server sparky db migrate
```

`sparky db migrate` applies all pending migrations and then creates or updates the tables LangGraph uses for checkpoints. Run it after your first start and after every pull that adds a migration. See the [CLI reference](../reference/cli.md#sparky-db) for the other commands (`status`, `current`, `history`, `downgrade`).

Two migrations belong to [documents](../user-guide/documents.md). **023** adds a full-text index on passages and a lookup by content hash, used for search and to spot a file you already uploaded. **024** creates the `document_collections` table. Both are PostgreSQL only. **025** creates `user_skills` and `user_skill_files`, the [skills](../user-guide/skills.md) users add (also PostgreSQL only). They are in the database dump; the built-in skills are in the repository and the server skills are in `SPARKY_SKILLS_DIR`, so back up that folder too.

Three migrations deserve care:

- **009** creates the knowledge graph. It reads `SPARKY_EMBEDDING_DIM` (default 768) from the environment of the process that runs it and sizes the `embedding` column from it. Set the variable before the first migration. Changing it later needs a new migration and a re-embedding of every item.
- **010** moves old knowledge into the new tables and then deletes the old rows. Its downgrade does nothing, so the deleted rows do not come back. Take a backup first if you upgrade from a version before the knowledge graph. It copies old `Concept` and `Memory` rows as shared knowledge without embeddings; run `sparky db backfill-embeddings --all` afterwards so they become searchable.
- **018** makes the self-model per user. Self nodes used to be global (`user_id` NULL). Each existing one is assigned to the user whose wording it carries (`provenance.self.text_author_user_id`), else the first user that contributed evidence, else the only user when exactly one exists. A node with none of these is deleted: there is nobody to own it. Contributions by other users are dropped, the admin-author keys are removed and `reflected: false` is added. It also creates the partial index `idx_kg_self_user`. Take a backup of the self rows first if you want to be able to restore them (`\copy (select * from kg_nodes where namespace='self') to stdout`). Its downgrade makes the nodes global again but cannot restore the dropped keys.

## Check the state

```bash
docker compose exec server sparky db status     # current and head revision, pending migrations
docker compose exec server sparky db current
```

## Back up

PostgreSQL is the store that matters, plus the original files of documents. Use the standard PostgreSQL tools inside the container:

```bash
docker compose exec postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc sparky_db' > sparky-backup.dump
```

Documents and their passages live in `kg_nodes`, and collections in `document_collections`, so the dump covers them and search keeps working after a restore. The original files are not in the database. Copy `agent/uploads/documents/` as well (or the directory in `SPARKY_DOCUMENT_STORE_DIR`) if you want to open or download the originals after a restore; copy the rest of `agent/uploads/` if you want older chat attachments. Keep the backups somewhere other than the Docker host.

## Restore

Stop the application services, restore into the database, and start them again:

```bash
docker compose stop server worker
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d sparky_db --clean --if-exists' < sparky-backup.dump
docker compose start server worker
docker compose exec server sparky db migrate
```

The backup command and a restore into a fresh, empty database (`pg_restore ... --clean --if-exists`) were run against a Sparky database of this version. The restore printed no errors, brought back the knowledge graph tables and recreated the `vector` extension. Restoring over a database that is in use was not tried. Try it on a copy first, and keep the application services stopped while you do it.

## Reset everything

```bash
docker compose down -v
```

This deletes the PostgreSQL, Redis and OmniRoute volumes. Nothing can be recovered afterwards.

## Maintenance commands

| Command | Use it to |
|---------|-----------|
| `sparky db backfill-embeddings [--limit N] [--all]` | Embed knowledge items that have no embedding yet (migrated rows). |
| `sparky db merge-persona-duplicates --user-id <id> [--dry-run]` | Merge exact-label duplicate persona items for one user. |
| `sparky db merge-duplicates --user-id <id> [--dry-run]` | Merge duplicate notes and entities, including notes that restate the same claim. See [Duplicates](../concepts/knowledge-graph.md#duplicates-same-claim-merge). |
| `sparky db backfill-entities --user-id <id> [--dry-run]` | Link a user's existing notes to the people, projects and things they are about. |
| `sparky db compile-history [--user-id <id>] [--limit N] [--dry-run]` | Compile existing chats into memory. Safe to repeat: chats already compiled are skipped. |

## Growth

Nothing prunes the checkpoint rows of a live chat; they are removed only when the chat is deleted. Finished scheduled runs are kept for 90 days (`SPARKY_SCHED_RETENTION_DAYS`) and MCP audit rows for 90 days (`SPARKY_MCP_AUDIT_RETENTION_DAYS`).
