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

-   **`stop`**: Cancel the running turn of the chat named by the frame's `chat_id` (default: the socket's open chat). Payload: `{}`. It works from any of the user's sockets, not only the one that sent the message, and is a no-op when nothing is running (a turn that only waits for an approval is closed instead, its command rejected). The web UI's Stop button (the send button while a turn runs) sends it. The server acknowledges at once; the turn finishes its clean-up in the background and then sends `status` with `state: "cancelled"`. With nothing running it answers `status` with `state: "idle"`.

### Server-to-Client Messages

These messages are how I communicate my internal state and responses to the client.

-   **`session_info`**: Sent by the server immediately after a successful `connect` request. It provides the client with the official `session_id` and indicates whether the session is new or reconnected.
-   **`thought`**: A message containing my internal reasoning or monologue. This provides transparency into my thought process as I work on a problem.
-   **`tool_use`**: A notification that I have decided to use a specific tool. The payload includes the `name` of the tool and the `args` I am passing to it.
-   **`tool_result`**: A message containing the outcome of a tool execution. It includes the `name` of the tool and the `result` it returned.
-   **`message`**: My final, user-facing response after my reasoning and tool use are complete.
-   **`status`**: A general-purpose message used to inform the client of my current status. Payload: `{"message": str, "state"?: "running" | "cancelled" | "idle"}`. `state: "running"` means a turn is in progress: it is sent to a socket that opens, switches to or reconnects to a chat meanwhile (right after `chat_ready`), the client shows "working" and shows nothing in the transcript. `state: "idle"` is sent in the same place when no turn is running (and in answer to a `stop` with nothing to stop): the client clears any stale "working", nothing is shown. `state: "cancelled"` means the turn was cancelled (stop, timeout, shutdown, chat deleted) and ends the "working" state; the message says why. A `message`, an `error` and a `cancelled` status are the closing frames of a turn: each ends "working". A plain `status` has no `state`. See [Turn lifecycle](#turn-lifecycle).
-   **`error`**: Sent if an error occurs during message processing.
-   **`user_message`**: A user message that did **not** come from this tab, sent to every tab that has the chat open *before* the turn starts, so the tab can show the incoming message and then the streamed reply. Payload: `{"text": str, "source": {"kind": "mcp", "client": "<client name>"} | null}`; the frame carries `user_id` and `chat_id`. It is sent for messages submitted through the remote MCP server (see [mcp_server.md](mcp_server.md)) and never for a message the tab itself sent over the WebSocket. The same `source` is stored on the user message and returned as `source` by `GET /api/chats/{id}/messages`.

-   **`approval_request`**: The agent paused before a gated action and waits for the user: a shell command (`execute`), a git change, or a write to a sensitive file (see [agent_runtime.md](agent_runtime.md)). Payload (the shape is the same for all of them): `{"run_id": str, "approval_id": str, "actions": [{"name": "execute" | "<git tool>" | "write_file" | "edit_file" | "delete", "args": {...}, "description": str}], "expires_at": "<UTC ISO-8601>"}`. For `execute`, `args.command` is the full command and is never shortened; for the others `description` carries the tool name, the path or git arguments and the change (file content is truncated there with a marker; `args` stays complete). The run status is `awaiting_approval` until a decision, expiry or a new user message. It is sent to every tab that has the chat open and again (replayed) when a tab opens, switches to or reconnects to the chat while the request is pending. Turns started through MCP are never asked (they are rejected automatically). Model: `ApprovalRequestPayload`.
-   **`approval_resolved`**: The request is closed: `{"run_id": str, "approval_id": str, "resolution": "approved" | "denied" | "expired" | "superseded" | "auto_rejected", "message"?: str}`. Sent to every tab so each one clears its card (`superseded` = a new user message replaced it). After `approved`/`denied` the turn continues and ends with the usual `message` frame. Model: `ApprovalResolvedPayload`.

## Turn lifecycle

A turn (one user message and the agent's work on it) belongs to the `(user, chat)`, not to the socket that sent the message. WebSocket turns run detached under the same `TurnRunner` as MCP `send_message` turns: one task per `(user, chat)`.

-   **Frames.** `status`, `thought`, `tool_use`, `tool_result`, `message`, `token_usage`, `error` and the approval frames go to every socket of that user that currently has the chat open, including sockets that connect later. The socket that sent the message does not get its own `user_message` echo; the user's other tabs do.
-   **Closing a socket does not cancel the turn.** A browser that reconnects (new socket connects, then the old one closes) loses nothing. If no socket of the user is connected at all, the turn still runs to completion; the reply is stored as usual and shows up when the user comes back. A turn waiting for a shell approval keeps the approval TTL (it is rejected when it expires).
-   **What cancels a turn:** a `stop` frame from any of the user's sockets; a new message in the same chat (it supersedes the running turn, whichever socket sent either; two simultaneous sends never run two turns on one thread); the turn running longer than its time limit (interactive chat turns: `SPARKY_TURN_TIMEOUT_SECONDS`, default 1800; `/research` runs: `SPARKY_RESEARCH_TIMEOUT_SECONDS`, default 10800; MCP `send_message` runs have no limit; `0` disables a limit); server shutdown; deleting the chat or its user (the turn leaves no note in a checkpoint that is going away). The first reason wins: a stop is never relabelled as a timeout or a supersede. A replacing turn starts only after the old turn finished writing its note (bounded wait).
-   **Reconnect.** When a socket sends `start_chat` / `switch_chat` for a chat with a turn in progress it gets `chat_ready`, then `status` with `state: "running"`, then a replay of any pending `approval_request`. The server decides running or idle and sends it as one step, ordered against the turn's closing frame, so a turn that ends during the reconnect never leaves the tab on "working". Frames sent before it was bound are not replayed: the UI loads the stored messages (tool calls, the question) over HTTP, then receives the new frames, and the final `message` arrives once.
-   **Cancelled marker.** A stopped, timed-out or shutdown turn sends `status` with `state: "cancelled"` (text: "The run was cancelled: ..."). A superseded turn sends nothing: the new turn's frames take over.

### What the agent keeps

A cancelled or failed turn leaves a trace in the agent's own history (the LangGraph checkpoint), never in the chat. What the turn added is decided by position (the messages after its own user message): nothing before it is touched, so a summarisation that replaced older messages during the turn is kept. The user's message stays. Tool calls that already completed (the AI tool-call message and its results) stay too, because the tools did run (file writes, sent messages); an AI message with some calls still without a result is rewritten to keep only the finished ones; unfinished calls and trailing partial AI text go, so the history stays valid for the model. One `AIMessage` note is appended:

| Cause | Note |
|---|---|
| a new message | `[This turn was cancelled before I replied: the user sent a new message.]` |
| `stop` | `[This turn was cancelled before I replied: the user pressed stop.]` |
| shutdown | `[This turn was cancelled before I replied: the server was shutting down.]` |
| timeout | `[This turn was cancelled before I replied: it ran longer than the time limit.]` |
| tools had run | `[This turn was cancelled after running some tools and before I replied: <why>. The completed tool calls above did happen.]` (same for errors and restarts) |
| an error | `[This turn failed with an error before I replied: <ExceptionType>: <one line, secrets removed, at most 160 chars>.]` |
| an error caused by the message itself | `[The user's previous message could not be processed and was not kept: <same one line>.]` and the message is removed |
| a killed server | `[This turn was interrupted by a server restart before I replied.]` (written before the next turn: only a tail that ends with tool calls without results is repaired; a thread paused for approval is left alone) |

A failure caused by the message (provider 400/413/422, context too long, content policy, an unusable image or attachment) would fail again on every later turn, so that message is not kept. Timeouts, 5xx, rate limits, network and tool errors keep it. If a second turn in a row fails with the same error signature the messages are removed too, so a thread can never get stuck. A turn cancelled before it reached the agent (while the chat or its tools were starting) still records its question and a note; if the chat could not even be obtained, an `error` frame says the message did not reach the assistant.

The note is marked (`additional_kwargs.sparky_turn_note`): it is not stored as a chat message, never sent as a `message` frame, and the knowledge-graph compiler skips it. The identity prompt tells the agent what these notes are, to say so plainly when asked what happened and to answer the unanswered question if the user still wants it. A rejected or expired approval already leaves a failed tool result carrying the reason ("user sent a new message", "approval expired", the user's reason), so it has no extra note.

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
| `knowledge` | `created`, `updated`, `deleted`, `reloaded`: any change to the knowledge graph (a compile, `remember`/`forget_memory`, a Brain "Forget", a chat delete that removed learned notes, a persona merge). At most one per compile. The Brain map refetches (debounced) | null, or a node id for a single self-node delete | `user` for persona, episode and private notes; `all` when shared domain or active self knowledge changed (deleting a pending, admin-only self node stays `admin`) |
| `oauth_app` | `created` (an app finished connecting through OAuth), `deleted` (the user or the app revoked its access) | OAuth client id | `user` (not part of the reconnect resync: refetch `GET /api/oauth/apps` after a reconnect) |
| `scheduled_task` | `created`, `updated` (task row changed: edited, paused, claimed by the scheduler, run finished), `deleted` | task id | `user` (refetch `GET /api/scheduled-tasks`) |
| `scheduled_task_run` | `updated` (a run was created or changed status) | run id | `user` (refetch the runs feed, and the chat list: a finished run has a chat) |

**Scopes.** `user` events go to all authenticated sockets of the owning user. `all` events go to the authenticated sockets of every connected user (an invalidation signal only: each client refetches through the API, which enforces visibility). `admin` events go to all authenticated sockets of every connected user who has the `admin` role. Only sockets that connected with a verified token receive `resource_event` frames; a socket opened with the deprecated bare `user_id` never does (ordinary chat frames are unaffected), and such a connect never changes a user's cached roles. Roles are recorded at authenticated connect time and forgotten on the user's last disconnect; the role assign/remove, deactivate and delete routes also update the cache in-process, so a revoked admin stops receiving admin-scope events at once and a new admin starts.

**No content.** Events never carry resource content: no chat names, message text, emails, env values or tokens. The client must refetch and let the HTTP API enforce authorization.

**Delivery.** At-most-once. Events are published to Redis (`REDIS_RESOURCE_EVENTS_CHANNEL`, default `sparky:resource-events`) by whichever process made the change (chat server or worker) and fanned out by the chat server. Nothing is queued or replayed: a dropped event (Redis outage, closed socket) is lost, so clients must refetch every resource they show after a WebSocket reconnect. Emitting never delays the caller: publishing is fire-and-forget on one dedicated thread with a small bounded backlog (overflow is dropped and counted), and after a publish failure publishing pauses for about 10 seconds. Each socket send has a 2 second timeout (a timeout drops the socket) and sockets are written concurrently.

**Unread indicator.** `GET /api/user/{uid}/chats` rows carry `unread_count` (visible assistant text messages saved after the chat's `last_read_at` property) and `unread` (`unread_count > 0`). A chat with no `last_read_at` (every chat that existed before the feature) counts as read. `POST /api/user/{uid}/chats/{cid}/read` sets `last_read_at` to now (idempotent) and `DELETE` on the same path ("mark as unread") moves it to just before the newest assistant message; both are owner-only (foreign chat 404, other path user 403), leave `updated_at` alone and emit `chat_list/updated`. Replies, scheduled-run output and approval pauses already emit one `chat_list/updated` per turn, which is what makes the sidebar refetch.

**Resync.** Because events can be lost while the chat server's subscriber is disconnected from Redis, after every successful re-subscribe (not the first subscribe) the server sends reload frames, all with `id` null: each connected authenticated user gets `chat_list/reloaded`, `mcp_server/reloaded` and `knowledge/reloaded` (`user` scope), and each connected admin additionally gets `mcp_server/reloaded`, `user/reloaded` and `env/reloaded` (`admin` scope). Clients treat `reloaded` as "refetch this resource".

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
