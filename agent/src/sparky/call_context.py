"""Identifiers that tie a tool call (and a thought) to the sub-agent that made it.

Stock Deep Agents stamps the ``task`` tool's call id on the run config of the
sub-agent it starts (``metadata["lc_subagent_tool_call_id"]``) and names the agent
(``metadata["lc_agent_name"]``). LangChain merges that config into every child run,
so the metadata of a callback tells which ``task`` call an inner tool call or model
call belongs to, also when several ``task`` calls run in parallel. Nothing here
changes what a tool does or what the model sees: these are identifiers for the UI.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

SUBAGENT_CALL_METADATA_KEY = "lc_subagent_tool_call_id"
AGENT_NAME_METADATA_KEY = "lc_agent_name"


@dataclass(frozen=True)
class CallIdentity:
    """Who a tool call or thought belongs to."""

    call_id: Optional[str] = None
    parent_call_id: Optional[str] = None
    agent: Optional[str] = None

    def event_kwargs(self, *, with_call_id: bool = True) -> Dict[str, Any]:
        """The identifiers that are set, as keyword arguments for an event."""
        fields = {
            "call_id": self.call_id if with_call_id else None,
            "parent_call_id": self.parent_call_id,
            "agent": self.agent,
        }
        return {k: v for k, v in fields.items() if v}


CALL_ID_KEYS = ("call_id", "parent_call_id", "agent")


def known_ids(ids: Mapping[str, Any]) -> Dict[str, Any]:
    """Only the call identifiers a frame carries; any other keyword is dropped.

    Event subscribers take ``**ids`` and pass them on; filtering through here
    means an unexpected key can never raise and lose a frame.
    """
    return {k: ids[k] for k in CALL_ID_KEYS if ids.get(k)}


def identity_from_metadata(
    metadata: Optional[Mapping[str, Any]], call_id: Optional[str] = None
) -> CallIdentity:
    """Build the identity of a call from run metadata and the tool call id."""
    meta = metadata or {}
    parent = meta.get(SUBAGENT_CALL_METADATA_KEY)
    agent = meta.get(AGENT_NAME_METADATA_KEY) if parent else None
    return CallIdentity(
        call_id=str(call_id) if call_id else None,
        parent_call_id=str(parent) if parent else None,
        agent=str(agent) if agent else None,
    )


# The identity of the wrapped (MCP / in-process) tool call that is running, set by
# MiddlewareToolWrapper so AgentOrchestrator.execute_tool_call can report it.
current_tool_call: ContextVar[Optional[CallIdentity]] = ContextVar(
    "sparky_current_tool_call", default=None
)
