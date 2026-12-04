"""Identity service.

The agent's identity is no longer loaded from the knowledge graph or summarised
by an LLM. It is the static core-directives text (``prompts/identity_prompt.md``
plus a short safety section) that ``sparky.context_assembler`` places at the top
of every turn's context block. This class only exposes that text.
"""

from typing import Any, Optional


class IdentityService:
    """Exposes the agent's core directives (the static identity text)."""

    def __init__(self, repository: Optional[Any] = None):
        # Kept so ``create_services`` callers can still pass a repository.
        self.repository = repository

    def get_directives(self) -> str:
        """Core directives text, as placed at the top of every turn's context."""
        from sparky.context_assembler import core_directives

        return core_directives()
