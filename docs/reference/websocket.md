# WebSocket protocol

This page is the reference for the WebSocket at `/ws/chat`: the frame format, every frame the client and the server send, the turn lifecycle, and the resource events that keep open tabs in sync.

The models are in `agent/src/models/websocket.py` and `agent/src/models/enums.py`. The server side is `websocket_endpoint` in `agent/src/servers/chat/chat_server.py`.

## Frame format

Every message is a JSON text frame:

```json
{"type": "message", "data": {"text": "Hello"}, "user_id": "<id>", "chat_id": "<id>"}
```

`type` is one of the names below. `data` depends on the type. `user_id` and `chat_id` are set by the server on frames about a chat.

## Connecting

1. Open `wss://<host>/ws/chat?token=<access token>`. The token can instead be sent in the first frame.
2. Send `connect` first. Anything else first gets an `error` frame ("First message must be 'connect' type") and the socket closes.
3. The server checks the token. A missing or invalid token gets an `error` and the socket closes. The server then loads the user's tools and sends `ready`.
4. Send `start_chat` (new or existing chat) or `switch_chat`. The server answers `chat_ready`.
5. Send `message` frames. Replies stream back as `thought`, `tool_use`, `tool_result`, `status`, `token_usage` and a final `message`.

!!! warning "Legacy unauthenticated connect"
    A `connect` frame with a bare `user_id` and no token is still accepted, marked deprecated in the code. The terminal client uses it. Such a socket gets chat frames but never receives resource events. See [Production and hardening](../operations/hardening.md#the-legacy-websocket-connect-path).

## Message types (`MessageType`)

### Client-to-server

-   **`connect`**: Must be the first frame. Payload: `{token?, user_id?, personality?, history?, chat_id?, chat_name?}`. `token` is the access token (or pass it in the URL). `user_id` is the deprecated path.
-   **`start_chat`**: Start or resume a chat. Payload: `{chat_id, chat_name?}`. The server answers `chat_ready` (or an `error`).
-   **`switch_chat`**: Move the socket to another chat. Payload: `{chat_id}`. The server answers `chat_ready`.
-   **`message`**: A user chat message. Payload: `{text, file_id?, task_id?}`. `file_id` names an uploaded attachment. This is the primary way a user talks to Sparky.
-   **`approval_decision`**: The user's answer to an `approval_request`. Payload: `{"run_id": str, "approval_id": str, "decisions": [{"type": "approve" | "reject", "message"?: str}]}` with exactly one decision per requested action, in order (all actions are decided together). The frame's `chat_id` names the chat. Only the chat's owner can decide and `run_id` and `approval_id` must be those of the request that is waiting (a run that runs two commands pauses twice: same `run_id`, a new `approval_id` each time); otherwise the server answers with an `error` frame and nothing runs. Model: `ApprovalDecisionPayload`.

-   **`stop`**: Cancel the running turn of the chat named by the frame's `chat_id` (default: the socket's open chat). Payload: `{}`. It works from any of the user's sockets, not only the one that sent the message, and is a no-op when nothing is running (a turn that only waits for an approval is closed instead, its command rejected). The web UI's Stop button (the send button while a turn runs) sends it. The server acknowledges at once; the turn finishes its clean-up in the background and then sends `status` with `state: "cancelled"`. With nothing running it answers `status` with `state: "idle"`.

### Server-to-client

-   **`ready`**: Sent once after `connect` and tool loading. Payload: `{tools_loaded}`, the number of tools cached so far. Tool discovery may still continue in the background.
-   **`tool_loading_progress`**: Progress while tools load. Payload: `{tool_name, status: "loading" | "loaded" | "error", message}`.
-   **`chat_ready`**: The chat is open. Payload: `{chat_id, is_new, model}`, where `model` is the model assigned to the chat.
-   **`token_usage`**: Tokens used by a turn. Payload: `{input_tokens, output_tokens, total_tokens, cached_tokens?}`.
-   **`personality`** and **`session_info`**: Defined in the enum for older clients. The server does not send `session_info` now.
-   **`thought`**: The agent's reasoning text as it works.
-   **`tool_use`**: The agent calls a tool. The payload has the tool `name` and its `args`.
-   **`tool_result`**: The outcome of a tool call. The payload has the tool `name`, the `result` and, when known, `status` (`success` or `error`).

    `thought`, `tool_use` and `tool_result` frames also carry optional identifiers (omitted when not set, so older clients are unaffected). They are identifiers only and add no content:

    | Field | On | Meaning |
    |---|---|---|
    | `call_id` | `tool_use`, `tool_result` | The id of the tool call. A `tool_result` has the `call_id` of the `tool_use` it answers, so concurrent calls of the same tool can be told apart. |
    | `parent_call_id` | all three | The `call_id` of the enclosing `task` call (the stock Deep Agents sub-agent tool), when the event happened inside a sub-agent. Absent for the main agent. The `task` call's own `tool_use` and `tool_result` are top level: their `call_id` is the value its children carry as `parent_call_id`. Parallel `task` calls each have their own id. |
    | `agent` | all three | The sub-agent's name (for example `researcher`, `general-purpose`) when `parent_call_id` is set. |

    The ids come from the callback metadata that Deep Agents sets on the sub-agent run (`lc_subagent_tool_call_id`, `lc_agent_name`) and the tool call id. The same fields are sent for scheduled-task runs (`utils/websocket_forwarder.py` and the Redis task event sink). They are also stored with the saved rows, see [HTTP API](http-api.md).
-   **`message`**: The final reply, sent when the agent has finished reasoning and using tools.
-   **`status`**: A status update for the client. Payload: `{"message": str, "state"?: "running" | "cancelled" | "idle"}`. `state: "running"` means a turn is in progress: it is sent to a socket that opens, switches to or reconnects to a chat meanwhile (right after `chat_ready`), the client shows "working" and shows nothing in the transcript. `state: "idle"` is sent in the same place when no turn is running (and in answer to a `stop` with nothing to stop): the client clears any stale "working", nothing is shown. `state: "cancelled"` means the turn was cancelled (stop, timeout, shutdown, chat deleted) and ends the "working" state; the message says why. A `message`, an `error` and a `cancelled` status are the closing frames of a turn: each ends "working". A plain `status` has no `state`. See [Turn lifecycle](#turn-lifecycle).
-   **`error`**: An error occurred while processing a frame.
-   **`user_message`**: A user message that did **not** come from this tab, sent to every tab that has the chat open *before* the turn starts, so the tab can show the incoming message and then the streamed reply. Payload: `{"text": str, "source": {"kind": "mcp", "client": "<client name>"} | null}`; the frame carries `user_id` and `chat_id`. It is sent for messages submitted through the remote MCP server (see [Remote MCP server](mcp-server.md)) and never for a message the tab itself sent over the WebSocket. The same `source` is stored on the user message and returned as `source` by `GET /api/chats/{id}/messages`.

-   **`approval_request`**: The agent paused before a gated action and waits for the user: a shell command (`execute`), a git change, or a write to a sensitive file (see [Safety](../concepts/safety.md)). Payload (the shape is the same for all of them): `{"run_id": str, "approval_id": str, "actions": [{"name": "execute" | "<git tool>" | "write_file" | "edit_file" | "delete", "args": {...}, "description": str}], "expires_at": "<UTC ISO-8601>"}`. For `execute`, `args.command` is the full command and is never shortened; for the others `description` carries the tool name, the path or git arguments and the change (file content is truncated there with a marker; `args` stays complete). The run status is `awaiting_approval` until a decision, expiry or a new user message. It is sent to every tab that has the chat open and again (replayed) when a tab opens, switches to or reconnects to the chat while the request is pending. Turns started through MCP are never asked (they are rejected automatically). Model: `ApprovalRequestPayload`.
-   **`approval_resolved`**: The request is closed: `{"run_id": str, "approval_id": str, "resolution": "approved" | "denied" | "expired" | "superseded" | "auto_rejected", "message"?: str}`. Sent to every tab so each one clears its card (`superseded` = a new user message replaced it). After `approved`/`denied` the turn continues and ends with the usual `message` frame. Model: `ApprovalResolvedPayload`.

## Turn lifecycle

A turn (one user message and the agent's work on it) belongs to the `(user, chat)`, not to the socket that sent the message. WebSocket turns run detached under the same `TurnRunner` as MCP `send_message` turns: one task per `(user, chat)`.

-   **Frames.** `status`, `thought`, `tool_use`, `tool_result`, `message`, `token_usage`, `error` and the approval frames go to every socket of that user that currently has the chat open, including sockets that connect later. The socket that sent the message does not get its own `user_message` echo; the user's other tabs do.
-   **Closing a socket does not cancel the turn.** A browser that reconnects (new socket connects, then the old one closes) loses nothing. If no socket of the user is connected at all, the turn still runs to completion; the reply is stored as usual and shows up when the user comes back. A turn waiting for a shell approval keeps the approval TTL (it is rejected when it expires).
-   **What cancels a turn:** a `stop` frame from any of the user's sockets; a new message in the same chat (it supersedes the running turn, whichever socket sent either; two simultaneous sends never run two turns on one thread); the turn running longer than its time limit (interactive chat turns: `SPARKY_TURN_TIMEOUT_SECONDS`, default 1800; `/research` runs: `SPARKY_RESEARCH_TIMEOUT_SECONDS`, default 10800; MCP `send_message` runs have no limit; `0` disables a limit); server shutdown; deleting the chat or its user (the turn leaves no note in a checkpoint that is going away). The first reason wins: a stop is never relabelled as a timeout or a supersede. A replacing turn starts only after the old turn finished writing its note (bounded wait).
-   **Reconnect.** When a socket sends `start_chat` / `switch_chat` for a chat with a turn in progress it gets `chat_ready`, then `status` with `state: "running"`, then a replay of any pending `approval_request`. The server decides running or idle and sends it as one step, ordered against the turn's closing frame, so a turn that ends during the reconnect never leaves the tab on "working". Frames sent before it was bound are not replayed: the UI loads the stored messages (tool calls, the question) over HTTP, then receives the new frames, and the final `message` arrives once.
-   **Cancelled marker.** A stopped, timed-out or shutdown turn sends `status` with `state: "cancelled"` (text: "The run was cancelled: ..."). A superseded turn sends nothing: the new turn's frames take over.

### What the agent keeps

A cancelled or failed turn leaves a trace in the agent's own history (the LangGraph checkpoint), never in the chat. What the turn added is decided by position (the messages after its own user message): nothing before it is touched, so a summarization that replaced older messages during the turn is kept. The user's message stays. Tool calls that already completed (the AI tool-call message and its results) stay too, because the tools did run (file writes, sent messages); an AI message with some calls still without a result is rewritten to keep only the finished ones; unfinished calls and trailing partial AI text go, so the history stays valid for the model. One `AIMessage` note is appended:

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
| `chat_list` | `updated` (a reply was stored, a task finished, a chat was marked read or unread) | null | `user` |
| `mcp_server` | `created`, `updated`, `deleted`, `reloaded` | server name or null | `user` for personal servers, `admin` for the system catalog |
| `tool_cache` | `reloaded` | null | same as the MCP change that caused it |
| `env` | `updated` | key name only | `admin` |
| `user` | `created`, `updated`, `deleted` | user id | `admin`; `updated` also goes to the user's own tabs (`user` scope) when roles or active/verified status change |
| `knowledge` | `created`, `updated`, `deleted`, `reloaded`: any change to the knowledge graph (a compile, `remember`/`forget_memory`, a Brain "Forget", a chat delete that removed learned notes, a persona merge). At most one per compile. The Brain map refetches (debounced) | null, or a node id for a single self-node delete | `user` for persona, episode and private notes; `all` when shared domain or active self knowledge changed (deleting a pending, admin-only self node stays `admin`) |
| `oauth_app` | `created` (an app finished connecting through OAuth), `deleted` (the user or the app revoked its access) | OAuth client id | `user` (not part of the reconnect resync: refetch `GET /api/oauth/apps` after a reconnect) |
| `scheduled_task` | `created`, `updated` (task row changed: edited, paused, claimed by the scheduler, run finished), `deleted` | task id | `user` (refetch `GET /api/scheduled-tasks`) |
| `scheduled_task_run` | `updated` (a run was created or changed status) | run id | `user` (refetch the runs feed, and the chat list: a finished run has a chat) |
| `team`, `team_member` | `created`, `updated`, `deleted` | team id (member events: the user id) | `user` (each member) and `admin` (refetch the teams) |
| `invite` | `created`, `updated` | invite id | `user` (members who may manage invitations) and `admin` |

**Scopes.** `user` events go to all authenticated sockets of the owning user. `all` events go to the authenticated sockets of every connected user (an invalidation signal only: each client refetches through the API, which enforces visibility). `admin` events go to all authenticated sockets of every connected user who has the `admin` role. Only sockets that connected with a verified token receive `resource_event` frames; a socket opened with the deprecated bare `user_id` never does (ordinary chat frames are unaffected), and such a connect never changes a user's cached roles. Roles are recorded at authenticated connect time and forgotten on the user's last disconnect; the role assign/remove, deactivate and delete routes also update the cache in-process, so a revoked admin stops receiving admin-scope events at once and a new admin starts.

**No content.** Events never carry resource content: no chat names, message text, emails, env values or tokens. The client must refetch and let the HTTP API enforce authorization.

**Delivery.** At-most-once. Events are published to Redis (`REDIS_RESOURCE_EVENTS_CHANNEL`, default `sparky:resource-events`) by whichever process made the change (chat server or worker) and fanned out by the chat server. Nothing is queued or replayed: a dropped event (Redis outage, closed socket) is lost, so clients must refetch every resource they show after a WebSocket reconnect. Emitting never delays the caller: publishing is fire-and-forget on one dedicated thread with a small bounded backlog (overflow is dropped and counted), and after a publish failure publishing pauses for about 10 seconds. Each socket send has a 2 second timeout (a timeout drops the socket) and sockets are written concurrently.

**Unread indicator.** Replies, scheduled-run output and approval pauses each emit one `chat_list/updated` per turn. That is what makes the sidebar refetch `unread_count`; see [HTTP API](http-api.md#chats).

**Resync.** Because events can be lost while the chat server's subscriber is disconnected from Redis, after every successful re-subscribe (not the first subscribe) the server sends reload frames, all with `id` null: each connected authenticated user gets `chat_list/reloaded`, `mcp_server/reloaded` and `knowledge/reloaded` (`user` scope), and each connected admin additionally gets `mcp_server/reloaded`, `user/reloaded` and `env/reloaded` (`admin` scope). Clients treat `reloaded` as "refetch this resource".

Code: `agent/src/events/resource_events.py` (event model and `emit_resource_event`), `agent/src/servers/chat/resource_events_subscriber.py` (delivery).

## Payload models

Each message type has a Pydantic model for `data` in `agent/src/models/websocket.py`, for example `ConnectPayload`, `StartChatPayload`, `ChatReadyPayload`, `ChatMessagePayload`, `ToolUsePayload`, `ToolResultPayload`, `TokenUsagePayload`, `ApprovalRequestPayload` and `ResourceEventPayload`. `WSMessage.from_text()` parses a frame and `to_text()` writes one. Parsing tolerates older or slightly malformed frames.

To add a frame type: add a `MessageType`, a payload model, handle it in `websocket_endpoint` and in the web UI's `App.js`.
