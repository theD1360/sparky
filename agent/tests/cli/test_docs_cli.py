"""``sparky docs self-sheet``: print, --write and --check."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from cli import app
from sparky import self_sheet


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def sheet_file(tmp_path, monkeypatch):
    path = tmp_path / "how-sparky-works.md"
    monkeypatch.setattr(self_sheet, "sheet_path", lambda: path)
    return path


def test_write_then_check_passes(runner, sheet_file):
    result = runner.invoke(app, ["docs", "self-sheet", "--write"])
    assert result.exit_code == 0, result.output
    assert sheet_file.read_text() == self_sheet.render_self_sheet()
    result = runner.invoke(app, ["docs", "self-sheet", "--check"])
    assert result.exit_code == 0 and "up to date" in result.output


def test_check_fails_with_the_command_when_stale_or_missing(runner, sheet_file):
    missing = runner.invoke(app, ["docs", "self-sheet", "--check"])
    assert missing.exit_code == 1 and self_sheet.REGENERATE_COMMAND in missing.output
    sheet_file.write_text("old text")
    stale = runner.invoke(app, ["docs", "self-sheet", "--check"])
    assert stale.exit_code == 1
    assert "differs" in stale.output and self_sheet.REGENERATE_COMMAND in stale.output
    assert sheet_file.read_text() == "old text"  # --check never writes


def test_without_flags_prints_the_sheet_and_both_flags_are_refused(runner, sheet_file):
    printed = runner.invoke(app, ["docs", "self-sheet"])
    assert printed.exit_code == 0 and printed.output == self_sheet.render_self_sheet()
    assert not sheet_file.exists()
    both = runner.invoke(app, ["docs", "self-sheet", "--check", "--write"])
    assert both.exit_code == 2


def test_registered_on_the_main_app(runner):
    result = runner.invoke(app, ["docs", "--help"])
    assert result.exit_code == 0 and "self-sheet" in result.output
