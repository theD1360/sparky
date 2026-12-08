"""Prompt management API endpoints."""

import asyncio
from typing import List

from fastapi import APIRouter
from pydantic import BaseModel

from sparky.slash_names import mcp_prompt_commands

router = APIRouter(prefix="/api", tags=["prompts"])


class PromptInfo(BaseModel):
    """Prompt information response model."""

    name: str  # the dashed command the user types: /report-issue
    description: str | None
    # The server's own prompt name, only when it differs from ``name`` (``report_issue``).
    prompt_name: str | None = None


# Slash commands the chat handles itself (not MCP prompts): sparky/plan_commands.py. Dashes are
# canonical; the underscore spellings still work but are not listed (sparky/slash_names.py).
_BUILTIN_COMMANDS = [
    PromptInfo(name="make-plan", description="Research a problem and save a draft plan to approve"),
    PromptInfo(name="execute-plan", description="Run an approved plan by name in this chat"),
]

# Soft ceiling so Help UI never hangs the event loop waiting on MCP stdio.
_CATALOG_API_TIMEOUT_S = 8.0


@router.get("/prompts", response_model=List[PromptInfo])
async def list_prompts():
    """
    Endpoint to list available prompts from the toolchain.

    Returns:
        List of available prompts with name and description
    """
    # Import here to avoid circular dependency
    from servers.chat.chat_server import _connection_manager

    # Get toolchain from connection manager (per-user toolchains)
    # For API endpoint, we'll return prompts from the first available toolchain
    # In the future, this could be user-specific
    if _connection_manager and _connection_manager.langchain_toolchains:
        # Get first available toolchain
        toolchain = next(iter(_connection_manager.langchain_toolchains.values()))
        try:
            prompts = await asyncio.wait_for(
                toolchain.list_prompts(), timeout=_CATALOG_API_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            return []
        # Prompts are (server_name, prompt_name) tuples. We don't have descriptions easily
        # available, so return names only, dashed (a prompt a built-in command answers to, or a
        # repeat, is left out; foo_bar and foo-bar together keep their real names).
        return [
            *_BUILTIN_COMMANDS,
            *(
                PromptInfo(
                    name=display,
                    description=None,
                    prompt_name=real if real != display else None,
                )
                for display, _, real in mcp_prompt_commands(prompts)
            ),
        ]
    else:
        # Return empty if no toolchain available yet
        return []
