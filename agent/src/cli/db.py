"""Database migration commands for Sparky CLI."""

import asyncio
import os
from typing import Optional
from pathlib import Path

import typer
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url

from cli.common import logger

db = typer.Typer(name="db", help="Database migration commands")


def _normalize_db_url(db_url: str) -> str:
    """Use psycopg v3 driver (project dependency) instead of default psycopg2."""
    if db_url.startswith("postgresql://") and not db_url.startswith(
        "postgresql+psycopg://"
    ):
        return db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if db_url.startswith("postgresql+asyncpg://"):
        return db_url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    if db_url.startswith("postgresql+psycopg2://"):
        return db_url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)
    return db_url


def get_alembic_config() -> Config:
    """Get Alembic configuration."""
    # Get the path to the alembic.ini file
    current_dir = Path(__file__).parent.parent / "database"
    alembic_ini_path = current_dir / "alembic.ini"

    if not alembic_ini_path.exists():
        logger.error(f"Alembic config not found at {alembic_ini_path}")
        raise typer.Exit(1)

    # Configure Alembic
    alembic_cfg = Config(str(alembic_ini_path))

    # Set database URL from environment or use default
    db_url = os.getenv("SPARKY_DB_URL")
    if not db_url:
        # Default to project root knowledge_graph.db if no env var is set
        project_root = Path(__file__).parent.parent.parent
        default_db_path = project_root / "knowledge_graph.db"
        db_url = f"sqlite:///{default_db_path}"

    db_url = _normalize_db_url(db_url)
    try:
        safe_url = make_url(db_url).render_as_string(hide_password=True)
    except Exception:
        safe_url = "<unparseable database URL>"
    logger.info(f"Using database URL: {safe_url}")
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Change to the database directory so migrations path is correct
    original_cwd = os.getcwd()
    os.chdir(current_dir)

    # Store the original working directory for restoration
    alembic_cfg._original_cwd = original_cwd

    return alembic_cfg


def _setup_checkpoint_tables(alembic_cfg: Config) -> None:
    """Create LangGraph checkpoint tables after migrations (PostgreSQL only)."""
    url = alembic_cfg.get_main_option("sqlalchemy.url") or ""
    if not url.startswith("postgresql"):
        return
    from sparky.checkpointing import close_checkpointer, setup_checkpointer

    async def _run() -> None:
        try:
            await setup_checkpointer()
        finally:
            await close_checkpointer()

    try:
        asyncio.run(_run())
    except Exception as e:
        logger.error(f"LangGraph checkpoint setup failed: {e}")
        raise typer.Exit(1)
    logger.info("✓ LangGraph checkpoint tables ready")


@db.command("migrate")
def run_migrations():
    """Run pending database migrations."""
    alembic_cfg = None
    try:
        alembic_cfg = get_alembic_config()
        logger.info("Running database migrations...")
        command.upgrade(alembic_cfg, "head")
        logger.info("✓ Database migrations completed successfully")
        _setup_checkpoint_tables(alembic_cfg)
    except Exception as e:
        logger.error(f"Migration failed: {e}")
        raise typer.Exit(1)
    finally:
        # Restore original working directory
        if alembic_cfg is not None and hasattr(alembic_cfg, "_original_cwd"):
            os.chdir(alembic_cfg._original_cwd)


@db.command("downgrade")
def downgrade_migration(
    revision: str = typer.Argument(..., help="Revision to downgrade to")
):
    """Downgrade to a specific migration revision."""
    try:
        alembic_cfg = get_alembic_config()
        logger.info(f"Downgrading to revision: {revision}")
        command.downgrade(alembic_cfg, revision)
        logger.info(f"✓ Successfully downgraded to {revision}")
    except Exception as e:
        logger.error(f"Downgrade failed: {e}")
        raise typer.Exit(1)


@db.command("current")
def show_current():
    """Show current migration version."""
    try:
        alembic_cfg = get_alembic_config()

        # Get current revision
        script = ScriptDirectory.from_config(alembic_cfg)

        # Get database connection to check current revision
        from sqlalchemy import create_engine

        # Create engine from config
        engine = create_engine(alembic_cfg.get_main_option("sqlalchemy.url"))

        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            current_rev = context.get_current_revision()

            if current_rev:
                logger.info(f"Current revision: {current_rev}")
            else:
                logger.info("No migrations applied yet")

    except Exception as e:
        logger.error(f"Failed to get current revision: {e}")
        raise typer.Exit(1)


@db.command("history")
def show_history():
    """Show migration history."""
    try:
        alembic_cfg = get_alembic_config()
        logger.info("Migration history:")
        command.history(alembic_cfg)
    except Exception as e:
        logger.error(f"Failed to show history: {e}")
        raise typer.Exit(1)


@db.command("init")
def initialize_db():
    """Initialize database and run all migrations."""
    alembic_cfg = None
    try:
        alembic_cfg = get_alembic_config()
        logger.info("Initializing database...")

        # Run all migrations
        command.upgrade(alembic_cfg, "head")
        _setup_checkpoint_tables(alembic_cfg)

        # Show current status
        # script = ScriptDirectory.from_config(alembic_cfg)

        # Get database connection to check current revision
        from sqlalchemy import create_engine

        # Create engine from config
        engine = create_engine(alembic_cfg.get_main_option("sqlalchemy.url"))

        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            current_rev = context.get_current_revision()

            logger.info("✓ Database initialized successfully")
            logger.info(f"Current revision: {current_rev}")

    except Exception as e:
        logger.error(f"Database initialization failed: {e}")
        raise typer.Exit(1)
    finally:
        # Restore original working directory
        if alembic_cfg is not None and hasattr(alembic_cfg, "_original_cwd"):
            os.chdir(alembic_cfg._original_cwd)


@db.command("create")
def create_migration(
    message: str = typer.Argument(..., help="Migration message"),
    autogenerate: bool = typer.Option(
        True,
        "--autogenerate/--no-autogenerate",
        help="Auto-generate migration from model changes",
    ),
):
    """Create a new migration."""
    try:
        alembic_cfg = get_alembic_config()

        if autogenerate:
            logger.info(f"Creating auto-generated migration: {message}")
            command.revision(alembic_cfg, message=message, autogenerate=True)
        else:
            logger.info(f"Creating empty migration: {message}")
            command.revision(alembic_cfg, message=message)

        logger.info("✓ Migration created successfully")

    except Exception as e:
        logger.error(f"Failed to create migration: {e}")
        raise typer.Exit(1)


@db.command("status")
def show_status():
    """Show detailed database status."""
    try:
        alembic_cfg = get_alembic_config()

        # Get current revision
        script = ScriptDirectory.from_config(alembic_cfg)

        # Get database connection to check current revision
        from sqlalchemy import create_engine

        # Create engine from config
        engine = create_engine(alembic_cfg.get_main_option("sqlalchemy.url"))

        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            current_rev = context.get_current_revision()

            logger.info("Database Status:")
            logger.info(f"  Current revision: {current_rev or 'None'}")

            # Check for pending migrations
            head_rev = script.get_current_head()
            if current_rev != head_rev:
                logger.info(f"  Head revision: {head_rev}")
                logger.info("  ⚠️  Pending migrations detected")
            else:
                logger.info("  ✓ Database is up to date")

    except Exception as e:
        logger.error(f"Failed to get database status: {e}")
        raise typer.Exit(1)


@db.command("backfill-embeddings")
def backfill_embeddings_command(
    limit: int = typer.Option(50, "--limit", min=1, help="Nodes to embed per batch"),
    all_batches: bool = typer.Option(
        False, "--all", help="Keep running batches until a batch embeds nothing"
    ),
):
    """Embed knowledge-graph nodes that have no embedding (e.g. migrated rows)."""
    from knowledge_graph.backfill import backfill_embeddings
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        store = KGStore(db_manager)
        total = {"embedded": 0, "failed": 0, "remaining": -1}
        try:
            while True:
                counts = await backfill_embeddings(store, limit=limit)
                total["embedded"] += counts["embedded"]
                total["failed"] += counts["failed"]
                total["remaining"] = counts["remaining"]
                logger.info(
                    "Batch: embedded=%d failed=%d remaining=%d",
                    counts["embedded"],
                    counts["failed"],
                    counts["remaining"],
                )
                if not all_batches or counts["embedded"] == 0:
                    break
        finally:
            await db_manager.close()
        return total

    try:
        total = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Embedding backfill failed: {e}")
        raise typer.Exit(1)
    logger.info(
        "✓ Backfill done: embedded=%d failed=%d remaining=%d",
        total["embedded"],
        total["failed"],
        total["remaining"],
    )
    if total["failed"] and not total["embedded"]:
        raise typer.Exit(1)


@db.command("merge-persona-duplicates")
def merge_persona_duplicates_command(
    user_id: str = typer.Option(..., "--user-id", help="User whose persona to clean"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would be merged without writing"
    ),
):
    """Merge a user's persona nodes with the same type, subject and label.

    Keeps the oldest node, unions provenance, merges summaries, re-points edges
    and sums their evidence. Idempotent; invalidates the persona/brain caches.
    """
    from knowledge_graph.maintenance import merge_persona_duplicates
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await merge_persona_duplicates(
                KGStore(db_manager), user_id, dry_run=dry_run
            )
        finally:
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Persona duplicate merge failed: {e}")
        raise typer.Exit(1)
    for group in report["groups"]:
        logger.info(
            "%s %r [%s]: kept %s, removed %d, evidence %s -> %s",
            "Would merge" if dry_run else "Merged",
            group["label"],
            group["node_type"],
            group["kept"],
            len(group["removed"]),
            group["evidence_before"],
            group.get("evidence_after", "-"),
        )
    logger.info(
        "✓ %d group(s), %d duplicate node(s) %s",
        len(report["groups"]),
        report["removed"],
        "found" if dry_run else "merged",
    )


@db.command("merge-duplicates")
def merge_duplicates_command(
    user_id: str = typer.Option(..., "--user-id", help="User whose notes to clean"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would be merged without writing"
    ),
    apply: bool = typer.Option(
        False, "--apply",
        help="Also rewrite repeated note summaries (they are only reported without it)",
    ),
):
    """Merge a user's duplicate notes and entities.

    Exact-label persona duplicates, duplicate entities (same key or alias) and
    notes that restate the same claim (same scope, compatible type, shared entity
    or subject, cosine >= SPARKY_KG_SAME_CLAIM_THRESHOLD and a model "same claim?"
    verdict; a failing model never merges). Idempotent.
    """
    from knowledge_graph.maintenance import merge_duplicates
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await merge_duplicates(
                KGStore(db_manager), user_id, dry_run=dry_run, apply_summaries=apply
            )
        finally:
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Duplicate merge failed: {e}")
        raise typer.Exit(1)
    verb = "Would merge" if dry_run else "Merged"
    for g in report["exact"]["groups"]:
        logger.info("%s exact %r [%s]: removed %d", verb, g["label"], g["node_type"],
                    len(g["removed"]))
    for g in report["entities"]:
        logger.info("%s entity %r: removed %d", verb, g["label"], len(g["removed"]))
    for c in report["claims"]:
        logger.info("%s same claim [%s]: %r <- %r", verb, c["namespace"],
                    c["kept_label"], c["removed_label"])
    logger.info("✓ %d note/entity node(s) %s (judge errors: %d); %d repeated summar%s %s",
                report["removed"], "found" if dry_run else "merged", report["judge_errors"],
                report["summaries_cleaned"], "y" if report["summaries_cleaned"] == 1 else "ies",
                "cleaned" if apply and not dry_run else "found (use --apply to rewrite)")


@db.command("merge-self-duplicates")
def merge_self_duplicates_command(
    user_id: str = typer.Option(
        "", "--user-id", help="Only this user's self-model (default: every user)"
    ),
    apply: bool = typer.Option(
        False, "--apply", help="Write the merges (without it nothing changes: dry run)"
    ),
):
    """Merge near-duplicate self-model nodes (same user, same kind).

    Dry run unless --apply. The oldest node of each group is kept: its evidence
    threads are unioned (a chat counts once), text a user stated explicitly is kept
    over a reflection's, edges are re-pointed. A pair whose merge would make
    text from a chat with outside content active is skipped. Pairs above
    SPARKY_SELF_DUP_THRESHOLD merge; a looser band is put to the same-claim judge
    (a failing judge never merges). Prints counts and ids only. Idempotent.
    """
    from knowledge_graph.maintenance import merge_self_duplicates
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await merge_self_duplicates(
                KGStore(db_manager), user_id or None, dry_run=not apply
            )
        finally:
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Self duplicate merge failed: {type(e).__name__}: {e}")
        raise typer.Exit(1)
    verb = "Merged" if apply else "Would merge"
    for p in report["pairs"]:
        logger.info("%s [%s] user %s: kept %s, removed %s (text: %s)", verb,
                    p["node_type"], p["user"], p["kept"], p["removed"],
                    p.get("text_from", "?"))
    for p in report.get("skipped_pairs", []):
        logger.info("Skipped [%s] user %s: kept %s, removed %s (%s)", p["node_type"],
                    p["user"], p["kept"], p["removed"], p.get("reason", "?"))
    logger.info(
        "✓ %d self node(s) %s across %d user(s) (judged %d, judge errors %d, "
        "skipped %d)%s",
        report["merged"], "merged" if apply else "found", report["users"],
        report["judged"], report["judge_errors"], report["skipped"],
        "" if apply else "; dry run, use --apply to write",
    )


@db.command("delegate-rows")
def delegate_rows_command(
    user_id: str = typer.Option(
        "", "--user-id", help="Only this user's rows (default: every user)"
    ),
    apply: bool = typer.Option(
        False, "--apply", help="Write the changes (without it nothing changes: dry run)"
    ),
    backup: str = typer.Option(
        "", "--backup", help="JSONL file for a backup of every row about to change (new "
        "file; required with --apply)"
    ),
):
    """Flag delegate chats and clean what they wrote about the account owner.

    Dry run unless --apply. A chat is a delegate chat when its FIRST stored user
    message opens the way a delegate introduces themself ("X here, working for the
    owner"; the same check the agent runs on a new chat) or the chat is already
    flagged. Persona rows learned only from such chats are deleted; rows that also
    cite other chats keep their text and lose only the delegate chats' sources and
    evidence; a self-model item marked "you told me" by a delegate chat becomes "told
    by <delegate>" and follows the normal evidence gate. Caches are dropped. Prints
    counts and ids only; the backup file (written before any change) holds the rows.
    """
    from knowledge_graph.maintenance import delegate_rows
    from knowledge_graph.store import KGStore

    if apply and not backup:
        logger.error("--backup is required with --apply")
        raise typer.Exit(2)

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await delegate_rows(
                KGStore(db_manager), apply=apply, backup_path=backup or None,
                user_id=user_id or None,
            )
        finally:
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Delegate row cleanup failed: {type(e).__name__}: {e}")
        raise typer.Exit(1)
    verb = "" if apply else "would be "
    logger.info(
        "Chats scanned (first user message): %d; delegate chats: %d (already flagged "
        "%d, %sflagged now %d)",
        report["chats_scanned"], report["delegate_chats"],
        report["chats_already_flagged"], verb, report["chats_to_flag"],
    )
    for key, label in (
        ("persona_deleted_ids", "persona row %sdeleted"),
        ("persona_trimmed_ids", "persona row %strimmed"),
        ("self_ids", "self node %sre-origined"),
    ):
        for node_id in report[key]:
            logger.info(label + ": %s", verb, node_id)
    for node_id in report["persona_review_ids"]:
        logger.info(
            "persona row %s: text may include delegate wording; review by hand",
            node_id,
        )
    logger.info(
        "✓ persona rows %sdeleted: %d; persona rows %strimmed: %d (flagged for hand "
        "review: %d; edges %d); self nodes %schanged to delegate origin: %d; users: %d%s",
        verb, report["persona_deleted"], verb, report["persona_trimmed"],
        len(report["persona_review_ids"]),
        report["edges_trimmed"], verb, report["self_origin_changed"],
        len(report["users"]),
        "" if apply else "; dry run, use --apply --backup FILE to write",
    )


@db.command("clean-empty-legacy")
def clean_empty_legacy_command(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="List the nodes that would be deleted, delete nothing"
    ),
):
    """Delete empty legacy concept/fact nodes left by the old-graph migration.

    Only shared nodes with a blank summary, no edge and no recorded source. Idempotent.
    """
    from knowledge_graph.maintenance import remove_empty_legacy_nodes
    from knowledge_graph.store import KGStore

    async def _run() -> list:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await remove_empty_legacy_nodes(KGStore(db_manager), dry_run=dry_run)
        finally:
            await db_manager.close()

    try:
        rows = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Empty legacy node cleanup failed: {e}")
        raise typer.Exit(1)
    for r in rows:
        logger.info("%s %s %r (%s)", "Would delete" if dry_run else "Deleted",
                    r["node_type"], r["label"], r["legacy_id"])
    logger.info("✓ %d empty legacy node(s) %s", len(rows), "found" if dry_run else "deleted")


@db.command("backfill-entities")
def backfill_entities_command(
    user_id: str = typer.Option(..., "--user-id", help="User whose notes to scan"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Propose entities and report, without writing"
    ),
):
    """Give a user's existing notes their entities (LLM pass, batched).

    Proposes the named things each note is about, verifies the names against the
    note's own text and links them through the same resolver as the compiler.
    Idempotent: scanned notes are skipped.
    """
    from knowledge_graph.entity_backfill import backfill_entities
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            return await backfill_entities(KGStore(db_manager), user_id, dry_run=dry_run)
        finally:
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Entity backfill failed: {e}")
        raise typer.Exit(1)
    for ex in report["examples"]:
        logger.info("%r -> %s", ex["note"], ", ".join(ex["about"]))
    logger.info(
        "✓ notes=%d linked_notes=%d entities_%s=%d links_%s=%d errors=%d",
        report["notes"], report["linked_notes"],
        "to_create" if dry_run else "created", report["entities_created"],
        "to_create" if dry_run else "created", report["links_created"],
        report["errors"],
    )


@db.command("compile-history")
def compile_history_command(
    user_id: Optional[str] = typer.Option(
        None, "--user-id", help="Only compile this user's chats"
    ),
    limit: Optional[int] = typer.Option(
        None, "--limit", min=1, help="Compile at most this many chats (oldest first)"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="List what would be compiled without calling the LLM"
    ),
):
    """Compile existing chats into long-term memory (facts, preferences, episodes).

    Incremental and safe to re-run: chats already compiled are skipped.
    """
    from knowledge_graph.backfill import compile_history
    from knowledge_graph.compiler import GraphCompiler
    from knowledge_graph.store import KGStore

    async def _run() -> dict:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            store = KGStore(db_manager)
            return await compile_history(
                store,
                GraphCompiler(store),
                user_id=user_id,
                limit=limit,
                dry_run=dry_run,
            )
        finally:
            try:
                from sparky.checkpointing import close_checkpointer

                await close_checkpointer()
            except Exception:
                pass
            await db_manager.close()

    try:
        totals = asyncio.run(_run())
    except Exception as e:
        logger.error(f"History compile failed: {e}")
        raise typer.Exit(1)
    logger.info("✓ Compile history done: %s", totals)


async def _resolve_user_id(db_manager, user: str) -> Optional[str]:
    """The id of the user named by an id, a username or an email; None if unknown."""
    from services.user_management_service import UserManagementService

    async with db_manager.SessionLocal() as session:
        service = UserManagementService(session)
        found = None
        try:
            found = await service.get_user_by_id(user)
        except Exception:
            found = None
        if not found:
            found = await service.get_user_by_username(user)
        if not found:
            found = await service.get_user_by_email(user)
        return str(found.id) if found else None


@db.command("outside-view")
def outside_view_command(
    user: str = typer.Option(..., "--user", help="User id, username or email"),
    chats: Optional[int] = typer.Option(
        None, "--chats", min=1, help="Recent chats to read (default 12, SPARKY_OUTSIDE_VIEW_CHATS)"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Run the reviewer and report, but store nothing"
    ),
):
    """Run the blind outside-view reviewer for one user, inline.

    A separate model call reads the user's recent chats (their own messages and the
    assistant's final replies only) and describes the assistant's habits without seeing
    its self-model. Observations are stored apart from the self-model and never change
    a view. Prints counts and ids only. The dry run still calls the model.
    """
    from knowledge_graph.outside_view import run_outside_view
    from knowledge_graph.store import KGStore

    async def _run() -> Optional[dict]:
        from commands.handlers.compile_graph import _get_connected_db_manager

        db_manager = await _get_connected_db_manager()
        try:
            uid = await _resolve_user_id(db_manager, user)
            if uid is None:
                return None
            return await run_outside_view(
                KGStore(db_manager), uid, chats=chats, dry_run=dry_run
            )
        finally:
            try:
                from sparky.checkpointing import close_checkpointer

                await close_checkpointer()
            except Exception:
                pass
            await db_manager.close()

    try:
        report = asyncio.run(_run())
    except Exception as e:
        logger.error(f"Outside view failed: {type(e).__name__}")
        raise typer.Exit(1)
    if report is None:
        logger.error("User not found")
        raise typer.Exit(1)
    logger.info(
        "✓ Outside view %s: status %s, %d chat(s) read, %d observation(s) kept, "
        "dropped %s, chats left out %s, run %s%s",
        "(dry run, nothing stored)" if dry_run else "done",
        report["status"], report["chats"], report["observations"],
        report["dropped"] or {}, report.get("excluded") or {}, report.get("run_id") or "-",
        ""
        if report["status"] not in ("no_chats", "too_few_chats")
        else f" (needs at least {report.get('min_chats', 3)} usable chats; nothing stored)",
    )
    if report.get("chat_ids"):
        logger.info("Chats read: %s", ", ".join(report["chat_ids"]))
