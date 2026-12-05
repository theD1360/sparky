"""Token usage service: reports the real token usage of a turn.

The numbers come from the provider's ``usage_metadata`` (what the model API
reported), never from a local guess.
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class TokenUsageService:
    """Extracts the actual token usage of a response and emits it as an event."""

    def __init__(
        self,
        events: Optional[Any] = None,
        provider: Optional[Any] = None,
    ):
        """Initialize the token usage service.

        Args:
            events: Optional events system for emitting token events.
            provider: Optional LLM provider whose responses carry the usage.
        """
        self.events = events
        self.provider = provider

    def set_events(self, events: Any) -> None:
        """Move this service onto the events bus that is actually in use.

        Services are built before the orchestrator, whose own ``Events`` instance
        is the one that gets dispatched on.
        """
        self.events = events

    async def emit_usage(self, usage_dict: Dict[str, int]) -> None:
        """Emit actual token usage event if events system is configured.

        Args:
            usage_dict: Dictionary with token counts (input_tokens, output_tokens, etc.)
        """
        if self.events:
            from events import BotEvents

            await self.events.async_dispatch(BotEvents.TOKEN_USAGE, usage_dict)
            logger.debug(
                "Emitted token usage: %s tokens", usage_dict.get("total_tokens", 0)
            )

    def extract_actual_usage(self, response: Any) -> Optional[Dict[str, int]]:
        """Extract actual token usage from provider response.

        Args:
            response: Provider-specific response object

        Returns:
            Dict with token usage or None if not available
        """
        if self.provider and hasattr(self.provider, "extract_token_usage"):
            return self.provider.extract_token_usage(response)
        return None
