"""``sparky db delegate-rows``: dry run by default, --apply needs --backup."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner

from cli import app

REPORT = {
    "applied": False, "chats_scanned": 5, "delegate_chats": 2, "chats_already_flagged": 0,
    "chats_to_flag": 2, "persona_deleted": 1, "persona_trimmed": 1, "edges_trimmed": 1,
    "self_origin_changed": 1, "users": ["u1"], "persona_deleted_ids": ["id-1"],
    "persona_trimmed_ids": ["id-2"], "persona_review_ids": ["id-2"], "self_ids": ["id-3"],
}


@pytest.fixture
def runner():
    return CliRunner()


def _run(runner, args):
    manager = AsyncMock()
    rows = AsyncMock(return_value=dict(REPORT))
    with patch("commands.handlers.compile_graph._get_connected_db_manager", AsyncMock(return_value=manager)), patch(
        "knowledge_graph.maintenance.delegate_rows", rows
    ):
        return runner.invoke(app, ["db", "delegate-rows", *args]), rows


def test_the_default_is_a_dry_run_that_prints_counts_and_ids(runner, caplog):
    import logging

    caplog.set_level(logging.INFO)
    result, rows = _run(runner, [])
    assert result.exit_code == 0, result.output
    assert rows.call_args.kwargs["apply"] is False and rows.call_args.kwargs["backup_path"] is None
    out = caplog.text
    assert "persona rows would be deleted: 1" in out and "dry run" in out
    assert "id-1" in out and "id-3" in out


def test_apply_without_a_backup_is_refused_and_writes_nothing(runner):
    result, rows = _run(runner, ["--apply"])
    assert result.exit_code == 2
    rows.assert_not_called()


def test_apply_with_a_backup_passes_it_on(runner, tmp_path):
    path = str(tmp_path / "b.jsonl")
    result, rows = _run(runner, ["--apply", "--backup", path, "--user-id", "u1"])
    assert result.exit_code == 0, result.output
    kw = rows.call_args.kwargs
    assert kw["apply"] is True and kw["backup_path"] == path and kw["user_id"] == "u1"
