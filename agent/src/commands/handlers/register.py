"""Handler registration for the Sparky command bus."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

_handlers_registered = False


def register_handlers() -> None:
    """Register command handlers idempotently."""
    global _handlers_registered
    if _handlers_registered:
        return

    from commands.bus_config import _ensure_router
    from commands.commands import (
        CompileGraphCommand,
        OutsideViewCommand,
        RunAgentTaskCommand,
        RunScheduledTaskCommand,
    )
    from commands.handlers.compile_graph import CompileGraphHandler
    from commands.handlers.outside_view import OutsideViewHandler
    from commands.handlers.run_agent_task import RunAgentTaskHandler
    from commands.handlers.run_scheduled_task import RunScheduledTaskHandler

    router = _ensure_router()
    router.register(RunAgentTaskCommand, RunAgentTaskHandler)
    router.register(CompileGraphCommand, CompileGraphHandler)
    router.register(RunScheduledTaskCommand, RunScheduledTaskHandler)
    router.register(OutsideViewCommand, OutsideViewHandler)
    _handlers_registered = True
    logger.info("Command handlers registered (RunAgentTask, CompileGraph, RunScheduledTask, OutsideView)")
