"""Enums for Sparky models."""

from enum import Enum


class ResponseStatus(str, Enum):
    """Status values for MCP tool responses."""

    SUCCESS = "success"
    ERROR = "error"
    EMPTY = "empty"


class MessageType(str, Enum):
    """WebSocket message types."""

    personality = "personality"
    message = "message"
    status = "status"
    error = "error"
    tool_use = "tool_use"
    tool_result = "tool_result"
    thought = "thought"
    connect = "connect"
    session_info = "session_info"
    tool_loading_progress = "tool_loading_progress"
    ready = "ready"
    start_chat = "start_chat"
    switch_chat = "switch_chat"
    chat_ready = "chat_ready"
    token_usage = "token_usage"
    resource_event = "resource_event"
    user_message = "user_message"
    approval_request = "approval_request"
    approval_decision = "approval_decision"
    approval_resolved = "approval_resolved"
    stop = "stop"  # client -> server: cancel the running turn of ``chat_id``
