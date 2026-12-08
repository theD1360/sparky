"""``draft_skill``: Sparky writes a skill for the user to review (never to switch on).

The tool saves a DISABLED skill of the calling user, with origin ``sparky`` and the chat id as
its source reference, so Settings can say "Drafted by Sparky in <chat>" and link to it. There
is no way for the tool to enable a skill, edit an existing one, or write to another user.

It refuses when there is nobody to review the draft (an unattended run has no user), in a
delegate chat (someone other than the owner is typing from the owner's account), and unless the
user's own message of this turn mentions a skill: text a web page or a document planted in the
context cannot cause a draft. It is offered to the main agent only, never to sub-agents.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from . import spec
from .service import OverrideRefused, SkillNameTaken, get_service

logger = logging.getLogger(__name__)

MAX_DRAFTS = 20
_ASKED = re.compile(r"\bskills?\b", re.IGNORECASE)

DRAFT_SKILL_DESCRIPTION = (
    "Save a skill for the user to review: reusable instructions (a SKILL.md) for a kind of task, "
    "for example after the user asks you to 'make a skill from what we just did'. Only call it "
    "when the user's own message asks for a skill. `name` is 1 to 64 lowercase letters, digits "
    "and hyphens (e.g. pdf-forms); `description` says what the skill does and when to use it "
    "(that is what you read later to decide when it applies; up to 1,024 characters); `body` is "
    "the markdown instructions. `files` optionally maps relative paths (e.g. reference.md) to "
    "text. The skill is saved SWITCHED OFF: you cannot enable it and nothing in it runs until the "
    "user reads it and turns it on in Settings, Skills. Tell the user that, and that they can "
    "edit it there. It does not work in unattended runs or delegate chats."
)

NOT_ASKED = (
    "Not done: the user's message does not ask for a skill. Ask them whether they want one "
    "before trying again."
)


async def draft_skill(
    name: str,
    description: str,
    body: str,
    files: Optional[Dict[str, str]] = None,
    *,
    user_id: Optional[str],
    thread_id: Optional[str],
    user_text: Optional[str],
    delegate: bool = False,
    service: Any = None,
) -> str:
    """Save the draft; the returned text is what the model is told (errors start with 'Error:')."""
    if not user_id:
        return (
            "Error: this is an unattended run with no user, so there is nobody to review a "
            "skill. Nothing was saved."
        )
    if delegate:
        return (
            "Error: this chat is with a delegate typing from the owner's account, so I do not "
            "add skills to the owner's list on their word. Nothing was saved; the owner can ask "
            "me from their own chat."
        )
    if not _ASKED.search(user_text or ""):
        return NOT_ASKED
    try:
        pkg = spec.package_from_editor(name.strip(), description, body, files=files)
    except spec.SkillError as exc:
        return f"Error: {exc}. Nothing was saved."
    pkg.source = "sparky"
    pkg.source_ref = (thread_id or "")[:200]
    svc = service or get_service()
    try:
        rows = await svc.store.list_skills(user_id)
        drafts = [r for r in rows if r.get("source") == "sparky" and not r.get("enabled")]
        if len(drafts) >= MAX_DRAFTS:
            return (
                f"Error: there are already {MAX_DRAFTS} drafts waiting for review. Ask the user "
                "to review or delete some in Settings, Skills first."
            )
        await svc.create(user_id, pkg)
    except SkillNameTaken:
        return (
            f"Error: the user already has a skill named '{pkg.name}'. Choose another name; I "
            "cannot change an existing skill."
        )
    except OverrideRefused:
        return f"Error: '{pkg.name}' is a built-in or server skill and cannot be replaced. Choose another name."
    except Exception:
        logger.warning("draft_skill failed", exc_info=True)
        return "Error: the skill could not be saved right now. Nothing was saved."
    note = ""
    if pkg.warnings:
        note = " Notes: " + "; ".join(pkg.warnings) + "."
    return (
        f"Saved '{pkg.name}' as a draft. It is switched off: tell the user to review it in "
        f"Settings, Skills, and switch it on when they are happy with it.{note}"
    )
