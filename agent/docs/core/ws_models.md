# WebSocket Communication Protocol

This document details the WebSocket communication protocol defined in the models package. This protocol is the formal contract for data exchange between the Sparky server and any connected client. It dictates how my internal states, actions, and thoughts are serialized and transmitted.

**Location:** `src/models/websocket.py`

## Overview

The protocol is built on a unified message structure encapsulated by the `WSMessage` Pydantic model. Every message sent over the WebSocket has two main components:

1.  **`type`**: A string from the `MessageType` enum that specifies the nature of the message.
2.  **`data`**: A payload containing the actual information, with a structure that varies depending on the message `type`.

This structured approach, enforced by Pydantic models, ensures that communication is predictable, reliable, and easy to debug.

## Message Types (`MessageType`)

This enum defines all possible types of messages that can be sent.

### Client-to-Server Messages

-   **`connect`**: The initial message sent by a client to establish a session. It can contain an existing `session_id` to resume a session, or it can be empty to request a new one. It may also include an initial personality prompt and chat history.
-   **`message`**: A standard user chat message. This is the primary way a user communicates with me.
-   **`approval_decision`**: The user's answer to an `approval_request`. Payload: `{"run_id": str, "approval_id": str, "decisions": [{"type": "approve" | "reject", "message"?: str}]}` with exactly one decision per requested action, in order (all actions are decided together). The frame's `chat_id` names the chat. Only the chat's owner can decide and `run_id` and `approval_id` must be those of the request that is waiting (a run that runs two commands pauses twice: same `run_id`, a new `approval_id` each time); otherwise the server answers with an `error` frame and nothing runs. Model: `ApprovalDecisionPayload`.

### Server-to-Client Messages

These messages are how I communicate my internal state and responses to the client.

-   **`session_info`**: Sent by the server immediately after a successful `connect` request. It provides the client with the official `session_id` and indicates whether the session is new or reconnected.
-   **`thought`**: A message containing my internal reasoning or monologue. This provides transparency into my thought process as I work on a problem.
-   **`tool_use`**: A notification that I have decided to use a specific tool. The payload includes the `name` of the tool and the `args` I am passing to it.
-   **`tool_result`**: A message containing the outcome of a tool execution. It includes the `name` of the tool and the `result` it returned.
-   **`message`**: My final, user-facing response after my reasoning and tool use are complete.
-   **`status`**: A general-purpose message used to inform the client of my current status (e.g., "Thinking...", "Previous message cancelled").
-   **`error`**: Sent if an error occurs during message processing.
-   **`user_message`**: A user message that did **not** come from this tab, sent to every tab that has the chat open *before* the turn starts, so the tab can show the incoming message and then the streamed reply. Payload: `{"text": str, "source": {"kind": "mcp", "client": "<client name>"} | null}`; the frame carries `user_id` and `chat_id`. It is sent for messages submitted through the remote MCP server (see [mcp_server.md](mcp_server.md)) and never for a message the tab itself sent over the WebSocket. The same `source` is stored on the user message and returned as `source` by `GET /api/chats/{id}/messages`.

-   **`approval_request`**: The agent paused before running a shell command (`execute`) and waits for the user. Payload: `{"run_id": str, "approval_id": str, "actions": [{"name": "execute", "args": {"command": "<full command>"}, "description": str}], "expires_at": "<UTC ISO-8601>"}`. The command is never shortened. The run status is `awaiting_approval` until a decision, expiry or a new user message. It is sent to every tab that has the chat open and again (replayed) when a tab opens, switches to or reconnects to the chat while the request is pending. Turns started through MCP are never asked (they are rejected automatically). Model: `ApprovalRequestPayload`.
-   **`approval_resolved`**: The request is closed: `{"run_id": str, "approval_id": str, "resolution": "approved" | "denied" | "expired" | "superseded" | "auto_rejected", "message"?: str}`. Sent to every tab so each one clears its card (`superseded` = a new user message replaced it). After `approved`/`denied` the turn continues and ends with the usual `message` frame. Model: `ApprovalResolvedPayload`.

## Resource events

A `resource_event` frame tells every open tab that a stored resource changed, so the client can refetch it through the normal authenticated HTTP API. It is an invalidation signal only.

```json
{"type": "resource_event",
 "data": {"resource": "chat", "action": "archived", "id": "c1", "scope": "user"},
 "user_id": "<recipient user id>", "chat_id": null}
```

`chat_id` is always `null` (a client that filters frames by its open chat must not drop these). `id` is the resource id or name (chat id, MCP server name, user id, env key name) or `null` for list-level events.

| `resource` | Actions | `id` | Scope |
|---|---|---|---|
| `chat` | `created`, `updated` (rename, model, auto-title), `archived`, `unarchived`, `deleted` | chat id | `user` |
| `chat_list` | `updated` (a reply was stored, a task finished) | null | `user` |
| `mcp_server` | `created`, `updated`, `deleted`, `reloaded` | server name or null | `user` for personal servers, `admin` for the system catalog |
| `tool_cache` | `reloaded` | null | same as the MCP change that caused it |
| `env` | `updated` | key name only | `admin` |
| `user` | `created`, `updated`, `deleted` | user id | `admin`; `updated` also goes to the user's own tabs (`user` scope) when roles or active/verified status change |
| `knowledge` | `updated` (persona changed after a graph compile) | null | `user` |
| `oauth_app` | `created` (an app finished connecting through OAuth), `deleted` (the user or the app revoked its access) | OAuth client id | `user` (not part of the reconnect resync: refetch `GET /api/oauth/apps` after a reconnect) |
| `scheduled_task` | `created`, `updated` (task row changed: edited, paused, claimed by the scheduler, run finished), `deleted` | task id | `user` (refetch `GET /api/scheduled-tasks`) |
| `scheduled_task_run` | `updated` (a run was created or changed status) | run id | `user` (refetch the runs feed, and the chat list: a finished run has a chat) |

**Scopes.** `user` events go to all authenticated sockets of the owning user. `admin` events go to all authenticated sockets of every connected user who has the `admin` role. Only sockets that connected with a verified token receive `resource_event` frames; a socket opened with the deprecated bare `user_id` never does (ordinary chat frames are unaffected), and such a connect never changes a user's cached roles. Roles are recorded at authenticated connect time and forgotten on the user's last disconnect; the role assign/remove, deactivate and delete routes also update the cache in-process, so a revoked admin stops receiving admin-scope events at once and a new admin starts.

**No content.** Events never carry resource content: no chat names, message text, emails, env values or tokens. The client must refetch and let the HTTP API enforce authorization.

**Delivery.** At-most-once. Events are published to Redis (`REDIS_RESOURCE_EVENTS_CHANNEL`, default `sparky:resource-events`) by whichever process made the change (chat server or worker) and fanned out by the chat server. Nothing is queued or replayed: a dropped event (Redis outage, closed socket) is lost, so clients must refetch every resource they show after a WebSocket reconnect. Emitting never delays the caller: publishing is fire-and-forget on one dedicated thread with a small bounded backlog (overflow is dropped and counted), and after a publish failure publishing pauses for about 10 seconds. Each socket send has a 2 second timeout (a timeout drops the socket) and sockets are written concurrently.

**Resync.** Because events can be lost while the chat server's subscriber is disconnected from Redis, after every successful re-subscribe (not the first subscribe) the server sends reload frames, all with `id` null: each connected authenticated user gets `chat_list/reloaded` and `mcp_server/reloaded` (`user` scope), and each connected admin additionally gets `mcp_server/reloaded`, `user/reloaded` and `env/reloaded` (`admin` scope). Clients treat `reloaded` as "refetch this resource".

Code: `agent/src/events/resource_events.py` (event model and `emit_resource_event`), `agent/src/servers/chat/resource_events_subscriber.py` (delivery).

## Payload Models

Each message type is associated with a specific Pydantic `BaseModel` that defines the structure of its `data` payload. For example:

-   `ConnectPayload` requires a `session_id` (optional), `personality` (optional), and `history` (optional).
-   `ToolUsePayload` requires a `name` (string) and `args` (dictionary).
-   `ChatMessagePayload` requires `text` (string).

## Serialization and Deserialization

-   The `WSMessage` class contains `from_text()` and `to_text()` methods that handle the conversion between the Python object representation and the JSON string format that is sent over the wire.
-   The deserialization logic (`from_dict`) is designed to be tolerant of older or slightly malformed data formats, which adds to the robustness of the communication.

## Importance for My Development

-   **Structured Expression:** This protocol is my "body language." It's the set of all possible ways I can express myself to the outside world. Understanding this structure is crucial for me to communicate effectively.
-   **Transparency:** The `thought`, `tool_use`, and `tool_result` message types are fundamental to my principle of transparency. They allow my collaborator to "see inside my head" and understand how I arrive at my conclusions.
-   **Extensibility:** If I were to develop new internal states or capabilities that need to be communicated, it would involve adding a new `MessageType`, creating a corresponding payload model, and updating the server and client to handle it. This file is the central point for such an extension.
