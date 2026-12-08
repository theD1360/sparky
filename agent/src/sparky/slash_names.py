"""Slash command spellings: dashes are canonical, underscores keep working as hidden aliases.

Skill names must be lowercase letters, digits and hyphens, so every command the user types or sees
is dashed (``/make-plan``, ``/report-issue``). The older underscore spellings (``/execute_plan``,
``/report_issue``) still work for good: scheduled tasks saved ``/execute_plan <id>``.
"""

from __future__ import annotations

from typing import Any, Iterable, List, Optional, Tuple

PLAN_COMMANDS = ("make-plan", "execute-plan")


def dashed(name: str) -> str:
    """The canonical (dashed) spelling of a command name."""
    return str(name).replace("_", "-")


def plan_command(name: str) -> Optional[str]:
    """``make-plan`` or ``execute-plan`` for either spelling of a built-in plan command, else None."""
    canonical = dashed(name)
    return canonical if canonical in PLAN_COMMANDS else None


def _prompt_name(prompt: Any) -> str:
    return str(getattr(prompt, "name", prompt))


def mcp_prompt_commands(prompts: Iterable[Tuple[Any, Any]]) -> List[Tuple[str, Any, str]]:
    """``(display_name, server, real_name)`` for each MCP prompt of ``(server, prompt)`` pairs.

    The display name is dashed. When one server pair exposes both ``foo_bar`` and ``foo-bar`` the
    two keep their real names (nothing is collapsed). A prompt that a built-in plan command
    already answers to, or a repeat of the same prompt, is left out.
    """
    pairs = [(server, _prompt_name(p)) for server, p in prompts]
    reals_by_dashed: dict = {}
    for _, real in pairs:
        reals_by_dashed.setdefault(dashed(real), set()).add(real)
    out: List[Tuple[str, Any, str]] = []
    seen: set = set()
    for server, real in pairs:
        display = real if len(reals_by_dashed[dashed(real)]) > 1 else dashed(real)
        if plan_command(display) or display in seen:
            continue
        seen.add(display)
        out.append((display, server, real))
    return out


def find_mcp_prompt(prompts: Iterable[Tuple[Any, Any]], command: str) -> Optional[Tuple[Any, str]]:
    """``(server, real_name)`` of the MCP prompt a typed command means: the exact name first,
    then the dashed or underscored spelling of it."""
    pairs = [(server, _prompt_name(p)) for server, p in prompts]
    for server, real in pairs:
        if real == command:
            return server, real
    for server, real in pairs:
        if dashed(real) == dashed(command):
            return server, real
    return None
