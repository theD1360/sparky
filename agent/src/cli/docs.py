"""``sparky docs``: generated documentation."""

import typer

from sparky import self_sheet

docs = typer.Typer(name="docs", help="Generated documentation", no_args_is_help=True)


@docs.command("self-sheet")
def self_sheet_command(
    check: bool = typer.Option(
        False, "--check", help="Exit 1 when the committed sheet differs from the code"
    ),
    write: bool = typer.Option(
        False, "--write", help=f"Regenerate {self_sheet.SHEET_RELATIVE_PATH}"
    ),
):
    """The "How I work" sheet, generated from the live code.

    With no flag, prints the sheet. ``--write`` regenerates the committed file;
    ``--check`` fails when it is stale (CI runs the same check as a unit test).
    """
    if check and write:
        typer.echo("Use either --check or --write, not both.", err=True)
        raise typer.Exit(2)
    if write:
        path = self_sheet.write_sheet()
        typer.echo(f"Wrote {self_sheet.SHEET_RELATIVE_PATH} ({path.stat().st_size} bytes)")
        return
    if check:
        message = self_sheet.check_sheet()
        if message:
            typer.echo(message, err=True)
            raise typer.Exit(1)
        typer.echo(f"{self_sheet.SHEET_RELATIVE_PATH} is up to date")
        return
    typer.echo(self_sheet.render_self_sheet(), nl=False)
