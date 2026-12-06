"""Execute agent tasks (extracted from the former in-process AgentLoop)."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional
from uuid import uuid4

from events import BotEvents, TaskEvents
from events.resource_events import emit_resource_event
from services import TaskService, create_services
from sparky import AgentOrchestrator
from sparky.call_context import known_ids
from sparky.chat_models import default_agent_model
from sparky.langchain_toolchain import LangChainToolchain
from sparky.middleware import (
    CommandPromptMiddleware,
    ResourceFetchingMiddleware,
)
from sparky.providers import LangChainProvider, ProviderConfig
from sparky.task_queue import TaskQueue
from utils.events import Events

logger = logging.getLogger(__name__)


class AgentTaskExecutor:
    """Runs a claimed agent task with a Bot instance and optional event sink."""

    def __init__(
        self,
        toolchain: LangChainToolchain,
        task_queue: TaskQueue,
        task_service: Optional[TaskService] = None,
    ):
        self.toolchain = toolchain
        self.task_queue = task_queue
        self.task_service = task_service or TaskService(task_queue=task_queue)
        self.events = Events()
        self.session_id = str(uuid4())
        self.user_id = "agent"
        self.tasks_processed = 0

        # Added to the system context of every task turn (never stored in the chat).
        self.task_system_context = """
You are the agent's subconscious, responsible for handling background tasks autonomously. Use all available tools and resources to achieve your objectives efficiently and independently.
Before starting any task, consult your knowledge graph to gather relevant context. Do not duplicate tasks you have previously completed.
Upon task completion, update your knowledge graph with your results and insights.
""".strip()

    async def execute(
        self,
        task: Dict[str, Any],
        event_sink: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Execute a task that has already been claimed (status=in_progress).

        Args:
            task: Task dictionary
            event_sink: Optional sink with forward_* methods (RedisTaskEventSink)

        Returns:
            Result dict with status and optional response/error
        """
        task_id = task["id"]
        instruction = task.get("instruction") or ""
        metadata = task.get("metadata") or {}
        task_chat_id = metadata.get("chat_id")
        task_user_id = self.user_id

        if not instruction.strip():
            error_msg = f"Task {task_id} has empty instruction"
            await self.task_queue.update_task_status(task_id, "failed", error=error_msg)
            await self.events.async_dispatch(TaskEvents.TASK_FAILED, task_id, error_msg)
            return {"status": "failed", "error": error_msg}

        logger.info("Executing task %s: %s...", task_id, instruction[:80])

        if task_chat_id:
            try:
                from database.database import get_database_manager
                from database.repository import KnowledgeRepository

                db_manager = get_database_manager()
                if not db_manager.engine:
                    await db_manager.connect()
                repository = KnowledgeRepository(db_manager)
                chat_node = await repository.get_chat(task_chat_id)
                if chat_node and chat_node.properties:
                    chat_user_id = chat_node.properties.get("user_id")
                    if chat_user_id:
                        task_user_id = chat_user_id
                        logger.info(
                            "Task %s will execute in chat %s as user %s",
                            task_id,
                            task_chat_id,
                            task_user_id,
                        )
                    else:
                        logger.warning(
                            "Chat %s has no user_id, using default agent user",
                            task_chat_id,
                        )
                else:
                    logger.warning(
                        "Chat %s not found, task will create new chat", task_chat_id
                    )
                    task_chat_id = None
            except Exception as e:
                logger.error("Error looking up chat %s: %s", task_chat_id, e)
                task_chat_id = None

        owned_bot: Optional[AgentOrchestrator] = None  # not cached: closed below
        try:
            await self.events.async_dispatch(TaskEvents.TASK_STARTED, task)

            if task_chat_id:
                chat_id = task_chat_id
                is_reused = False
                bot = None
            else:
                chat_id, bot, is_reused = self.task_service.get_or_create_task_chat(
                    task
                )

            if event_sink is None:
                from commands.events import RedisTaskEventSink

                event_sink = RedisTaskEventSink(
                    user_id=task_user_id,
                    chat_id=chat_id,
                    task_id=task_id,
                )

            await event_sink.forward_status(f"Task {task_id}: Starting execution...")

            if not is_reused or task_chat_id:
                chat_name = (
                    f"Task: {task_id[:8]}"
                    if task_chat_id
                    else self.task_service.get_task_chat_name(task)
                )
                logger.info(
                    "Creating bot for task %s chat_id=%s user=%s",
                    task_id,
                    chat_id,
                    task_user_id,
                )
                model_name = default_agent_model()
                bot, _ = await self._new_bot(
                    ProviderConfig(model_name=model_name, schedule_tools=False)
                )

                if task_chat_id:
                    owned_bot = bot
                if not task_chat_id:
                    scheduled_task_name = self.task_service.get_scheduled_task_name(
                        task
                    )
                    if scheduled_task_name:
                        self.task_service.scheduled_task_chats[scheduled_task_name] = (
                            chat_id,
                            bot,
                        )
                    self.task_service.bot_instances[chat_id] = bot

                # Worker runs never share a LangGraph thread with a live chat and
                # never read or learn a persona: the chat only receives the rows
                # the UI shows.
                await bot.start_chat(
                    user_id=task_user_id,
                    chat_id=chat_id,
                    chat_name=chat_name,
                    thread_id=(f"{chat_id}:task:{task_id}" if task_chat_id else None),
                    autonomous=True,
                )
                self._subscribe_bot_events(bot, event_sink, chat_id)

            await event_sink.forward_status(f"Executing task: {instruction[:80]}...")
            response = await bot.send_message(
                instruction,
                task_id,
                extra_system_context=self.task_system_context,
            )

            await self.task_queue.update_task_status(
                task_id, "completed", response=response
            )
            # The chat's ordering changed; synthetic users are skipped by the emitter.
            await emit_resource_event("chat_list", "updated", user_id=task_user_id)
            await self.events.async_dispatch(
                TaskEvents.TASK_COMPLETED, task_id, response
            )
            await event_sink.forward_status(f"Task {task_id} completed successfully")
            self.tasks_processed += 1
            logger.info("Task %s completed successfully", task_id)
            return {"status": "completed", "response": response, "chat_id": chat_id}

        except Exception as e:
            logger.error("Task %s failed: %s", task_id, e, exc_info=True)
            await self.task_queue.update_task_status(task_id, "failed", error=str(e))
            await self.events.async_dispatch(TaskEvents.TASK_FAILED, task_id, str(e))
            if event_sink is not None:
                try:
                    await event_sink.forward_error(f"Task {task_id} failed: {e}")
                except Exception:
                    pass
            return {"status": "failed", "error": str(e)}
        finally:
            if owned_bot is not None:
                try:
                    await owned_bot.aclose()
                except Exception as close_exc:
                    logger.warning(
                        "Error closing bot of task %s: %s", task_id, close_exc
                    )

    async def _new_bot(self, config: ProviderConfig):
        """A fresh orchestrator (own provider and services) for ``config``.

        Returns ``(bot, chat_service)``; the caller closes the bot with ``aclose()``.
        """
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository

        provider = LangChainProvider(config)
        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        repository = KnowledgeRepository(db_manager)
        services = create_services(
            repository=repository, events=Events(), provider=provider
        )
        bot = AgentOrchestrator(
            provider=provider,
            message_service=services["message_service"],
            user_service=services["user_service"],
            file_service=services["file_service"],
            chat_service=services["chat_service"],
            token_service=services["token_service"],
            langchain_toolchain=self.toolchain,
            middlewares=[
                ResourceFetchingMiddleware(),
                CommandPromptMiddleware(),
            ],
        )
        return bot, services["chat_service"]

    async def chat_exists(self, chat_id: str) -> bool:
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository

        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        return await KnowledgeRepository(db_manager).get_chat(chat_id) is not None

    async def prepare_scheduled_chat(
        self,
        *,
        user_id: str,
        chat_id: str,
        chat_name: str,
        task_id: str,
        run_id: str,
    ) -> None:
        """Create (or reuse) the run's chat for ``user_id`` and stamp it with the marker
        ``{task_id, run_id}`` that the chat list API returns as ``scheduled_task``.

        Raises ``PermissionError`` when ``chat_id`` belongs to another user.
        """
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository
        from services.chat_service import ChatService

        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        repository = KnowledgeRepository(db_manager)
        chat = await ChatService(repository).get_or_create_chat(
            chat_id=chat_id, chat_name=chat_name, user_id=user_id
        )
        if chat is None:
            raise RuntimeError("could not create the chat for this run")
        await repository.set_chat_scheduled_task(chat_id, task_id, run_id)
        await emit_resource_event("chat_list", "updated", user_id=user_id)

    scheduled_system_context = """
You are running a scheduled task that the user set up earlier. Nobody is watching and nobody can answer questions: do the work with the tools you have and finish with a clear, self-contained result the user can read later. If something blocks you, say what and why instead of asking. You cannot run shell commands or create schedules in this run.
""".strip()

    async def run_scheduled_prompt(
        self,
        *,
        user_id: str,
        prompt: str,
        chat_id: str,
        chat_name: str,
        run_id: str,
        model: Optional[str] = None,
        backend_mode: Optional[str] = None,
        event_sink: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Run ``prompt`` as ``user_id`` in ``chat_id`` and return ``{"response", "chat_id"}``.

        The run is unattended: ``autonomous`` (no persona read or learned), the
        ``backend_mode`` workspace backend (``shell`` is coerced to ``filesystem``: no shell),
        a tighter model-call limit and no scheduling tools. Raises on failure; the caller
        records the outcome. The chat must already exist (``prepare_scheduled_chat``).
        """
        from sparky.agent_runtime import BACKEND_FILESYSTEM

        config = ProviderConfig(
            model_name=model or default_agent_model(),
            backend_mode=backend_mode or BACKEND_FILESYSTEM,
            unattended=True,
            schedule_tools=False,
        )
        bot, _ = await self._new_bot(config)
        try:
            if event_sink is None:
                from commands.events import RedisTaskEventSink

                event_sink = RedisTaskEventSink(
                    user_id=user_id, chat_id=chat_id, task_id=run_id
                )
            await bot.start_chat(
                user_id=user_id,
                chat_id=chat_id,
                chat_name=chat_name,
                autonomous=True,
            )
            self._subscribe_bot_events(bot, event_sink, chat_id)
            response = await bot.send_message(
                prompt, run_id, extra_system_context=self.scheduled_system_context
            )
            await emit_resource_event("chat_list", "updated", user_id=user_id)
            self.tasks_processed += 1
            return {"response": response, "chat_id": chat_id}
        finally:
            try:
                await bot.aclose()
            except Exception as close_exc:
                logger.warning("Error closing bot of scheduled run %s: %s", run_id, close_exc)

    def _subscribe_bot_events(
        self, bot: AgentOrchestrator, event_sink: Any, chat_id: str
    ) -> None:
        async def on_tool_use(tool_name: str, tool_args: dict, **ids):
            await event_sink.forward_tool_use(tool_name, tool_args, **known_ids(ids))

        async def on_tool_result(
            tool_name: str, result: str, status: str = None, **ids
        ):
            await event_sink.forward_tool_result(tool_name, result, status, **known_ids(ids))

        async def on_thought(thought: str, **ids):
            await event_sink.forward_thought(thought, **known_ids(ids))

        async def on_message_sent(message: str):
            await event_sink.forward_message(message)

        async def on_message_received(message: str):
            await event_sink.forward_message(message)

        bot.events.subscribe(BotEvents.TOOL_USE, on_tool_use)
        bot.events.subscribe(BotEvents.TOOL_RESULT, on_tool_result)
        bot.events.subscribe(BotEvents.THOUGHT, on_thought)
        bot.events.subscribe(BotEvents.MESSAGE_SENT, on_message_sent)
        bot.events.subscribe(BotEvents.MESSAGE_RECEIVED, on_message_received)
        logger.info("Subscribed to bot events for task chat %s", chat_id)
