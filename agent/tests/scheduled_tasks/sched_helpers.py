"""Helpers shared by the scheduled-task tests."""

from __future__ import annotations

from types import SimpleNamespace

HOURLY = {"kind": "cron", "cron": "0 * * * *", "timezone": "UTC"}


def spec(name="t", prompt="Reply with the single word pong", schedule=None, **extra):
    return {"name": name, "prompt": prompt, "schedule": schedule or dict(HOURLY), **extra}


async def force_due(db, task_id: str, delta_seconds: float):
    """Make a task due ``delta_seconds`` ago (a past ``next_run_at``)."""
    from datetime import timedelta

    from sqlalchemy import text

    from services.schedule_math import utcnow

    async with db.get_session() as s:
        await s.execute(
            text("UPDATE scheduled_tasks SET next_run_at = :t WHERE id = :i"),
            {"t": utcnow() - timedelta(seconds=delta_seconds), "i": task_id},
        )


class FakeExecutor:
    """Stands in for AgentTaskExecutor in handler tests."""

    def __init__(self, behaviour=None):
        self.behaviour = behaviour
        self.prepared: list[dict] = []
        self.prompts: list[dict] = []
        self.existing_chats: set[str] = set()

    async def chat_exists(self, chat_id):
        return chat_id in self.existing_chats

    async def prepare_scheduled_chat(self, **kw):
        self.prepared.append(kw)
        self.existing_chats.add(kw["chat_id"])

    async def run_scheduled_prompt(self, **kw):
        self.prompts.append(kw)
        if self.behaviour is not None:
            await self.behaviour(kw)
        return {"response": "pong", "chat_id": kw["chat_id"]}


def user_ns(user_id: str):
    return SimpleNamespace(id=user_id)
