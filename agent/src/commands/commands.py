"""Command DTOs for the Sparky command bus."""

from typing import Optional

from command_bus import CommandMessage


class RunAgentTaskCommand(CommandMessage):
    """Execute a pending agent task by knowledge-graph task id."""

    task_id: str


class CompileGraphCommand(CommandMessage):
    """Compile a LangGraph checkpoint into the knowledge graph."""

    thread_id: str
    checkpoint_id: str
    mode: str = "chat"
    user_id: Optional[str] = None


class RunScheduledTaskCommand(CommandMessage):
    """Execute one queued run of a user's scheduled task (``scheduled_task_runs.id``)."""

    run_id: str


class OutsideViewCommand(CommandMessage):
    """Run the blind outside-view reviewer over one user's recent chats."""

    user_id: str
