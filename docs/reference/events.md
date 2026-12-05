# Internal event types

This page lists the internal event names used by the event bus in `agent/src/events/` (`BotEvents` and `TaskEvents`).

They are not the WebSocket frames; for those see [WebSocket protocol](websocket.md).

The module is the central hub for all event type definitions used within the Sparky system. Centralizing these event names prevents circular import issues and provides a clear overview of the types of messages that flow through the application's event bus.

These events are used to communicate between components, such as the orchestrator, the token usage service and the `TaskQueue`, without creating direct dependencies between them.

## `BotEvents`

This class contains events directly related to the bot's core operations and its interaction with the user.

*   `LOAD`: Defined for the start of a session; the orchestrator subscribes legacy `on_load` callbacks to it but does not dispatch it.
*   `CHAT_STARTED`: Dispatched by the orchestrator when `start_chat` finishes.
*   `MESSAGE_SENT`: Fired by the orchestrator with the user's message at the start of a turn; the handler saves it as a `ChatMessage`.
*   `MESSAGE_RECEIVED`: Fired with the model's final answer; the handler saves it as a `ChatMessage`.
*   `TURN_COMPLETE`: Defined for the end of a turn; not dispatched by the current orchestrator.
*   `TOOL_USE`: Triggered when the bot decides to use a tool. The event data includes the tool name and its arguments.
*   `TOOL_RESULT`: Fired when a tool has finished execution, containing the result of the operation.
*   `THOUGHT`: Emitted when the bot has an internal thought or reasoning step.
*   `SUMMARIZED`: Defined, but not dispatched by the current code (summarization is done by `SummarizationMiddleware` inside the graph).
*   `TOKEN_USAGE`: Actual token usage of a turn.

There are no knowledge or memory events any more. Knowledge is compiled in the background by the `CompileGraph` command (see [How Sparky remembers](../concepts/memory.md)), which is a command-bus message, not an event.

## `TaskEvents`

This class contains events related to the background `TaskQueue`.

*   `TASK_ADDED`: Fired when a new task is added to the queue.
*   `TASK_AVAILABLE`: Indicates that there is a task in the queue ready to be processed.
*   `TASK_STARTED`: Triggered when a background worker picks up and starts a task.
*   `TASK_COMPLETED`: Fired when a task is successfully completed.
*   `TASK_FAILED`: Fired if a task fails during execution.
*   `TASK_STATUS_CHANGED`: A general event that is fired whenever a task's status changes (e.g., from `pending` to `in_progress`).
