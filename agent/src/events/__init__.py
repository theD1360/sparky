"""Event type definitions for the system.

This module contains all event name constants used throughout the system.
Event types are organized into separate modules for better separation of concerns.
"""

from .bot_events import BotEvents
from .task_events import TaskEvents

__all__ = ["BotEvents", "TaskEvents"]

