# Web UI server state

This page explains which web UI state lives in the TanStack Query cache and which stays local, with the files and rules that govern it.

Stored server resources are loaded and cached with TanStack Query (`@tanstack/react-query` v5). The live turn is
not: it stays local state in `App.js`.

## What lives where

| In TanStack Query (`src/query/`) | Local state (`App.js` and components) |
| --- | --- |
| Chat lists: `qk.chats.active(userId)` and `qk.chats.archived(userId)` (shared prefix `qk.chats.all(userId)`) | Transcript (`chatMessages`), streaming tool and thought frames |
| Models list and server default (`qk.models()`) | Token usage, estimates, typing indicator |
| The account (`qk.me()`) | First-message flow, pending start, readiness, drafts |
| User MCP servers (`qk.userMcpServers(userId)`) | WebSocket lifecycle and connection status |
| Scheduled tasks, their runs and the run feed (`qk.scheduledTasks`, `qk.scheduledTaskRuns`, `qk.scheduledTaskRunFeed`) | Task dialog form, open drawer and confirm dialogs, the toast queue |
| Admin: MCP servers, users, env, system, tool cache | Forms, dialogs, rename field, selected model of the open chat |

Rule: if the server stores it and more than one place or tab can change it, it is a query. If it only describes
what is happening in this tab right now, it is local state. Nothing outside the query cache keeps a copy of a list.
Chat history loading is not a query yet.

Authentication identity (token, `user`) stays in `AuthProvider`; queries read it through `useAuth()` and are
`enabled` only when a token or user exists.

## Files

- `queryClient.js`: the one `QueryClient` (`staleTime` 30s, `retry` 1 for queries and never for 401/403/404, mutations
  do not retry, `refetchOnWindowFocus`).
- `QueryProvider.js`: provides it inside `AuthProvider`; empties the cache when the signed-in user signs out or changes.
- `keys.js`: the key factory `qk`. Every `useQuery`, `setQueryData` and invalidation goes through it.
- `chatCache.js`: pure transforms of the chat list (rename, archive, remove, provisional row, merge, selectors).
- `hooks/`: `useChats`, `useChatMutations` (rename, archive, unarchive, delete, set model), `useModels`, `useMe`,
  `useUserMcpServers` (+ add, update, delete, reload), `useAdmin` (one query and its mutations per admin tab),
  `useScheduledTasks` (list, run feed, runs of one task, create, update, optimistic pause/resume and delete, run now,
  debounced schedule preview), `useRunNotifications` (toast source), `useTasksIndicator` (sidebar dot).
- `resourceEvents.js`: `invalidationsFor(event, { userId })` (pure) and `applyResourceEvent(queryClient, event, ctx)`.
- HTTP helpers live in `services/api.js` (`apiRequest` throws an `ApiError` with `status` and `detail` on non-2xx).

## Mutations

Chat mutations are optimistic: `onMutate` cancels in-flight list fetches and edits the chat's row (rename and model
patch fields; delete removes the row; archive and unarchive move it between the active and archived caches, or just
remove it from active when the archived list is not loaded). `onError` applies the inverse edit to that one row
(old field values, reinsert at the old position, move back), never a whole-list snapshot, so another in-flight
mutation's edit survives. `onSettled` invalidates `qk.chats.all(userId)` (both lists), so the server's version always
wins.

The two lists are separate queries because the route has no archived-only filter and pages at 100 rows: active uses
`include_archived=false`, so archived chats can never push active ones out; archived (`include_archived=true`,
`limit=500`, filtered client-side) is fetched the first time the sidebar's archived section opens, then kept fresh. Components call `mutateAsync` and keep their own navigation, confirm dialogs and
error presentation.

## Resource events

The server pushes this frame on the chat WebSocket:

```json
{"type": "resource_event",
 "data": {"resource": "chat", "action": "updated", "id": "<id or null>", "scope": "user"},
 "user_id": "<recipient>", "chat_id": null}
```

Events carry no content, they only say what to refetch. `App.js` handles them before the chat-id filter (they have
`chat_id: null`) and calls `applyResourceEvent`.

| resource | invalidates |
| --- | --- |
| `chat`, `chat_list` | `qk.chats.all(userId)` (both lists); `chat/deleted` also removes the chat's cached entries and row |
| `mcp_server`, scope user | `qk.userMcpServers(userId)` |
| `mcp_server`, scope admin | `qk.admin.mcpServers()`, `qk.admin.toolCache()` |
| `user`, scope admin | `qk.admin.users()` |
| `user`, scope user | `qk.me()` |
| `env` | `qk.admin.env()` |
| `tool_cache` | `qk.admin.toolCache()`, `qk.userMcpServers(userId)` |
| `scheduled_task` | `qk.scheduledTasks(userId)`, `qk.scheduledTaskRunFeed(userId)` |
| `scheduled_task_run` | `qk.scheduledTasks(userId)`, `qk.scheduledTaskRuns(userId)` (prefix: every task's run list), `qk.scheduledTaskRunFeed(userId)`, `qk.chats.all(userId)` |
| `team`, `team_member` | `qk.teams(userId)` (prefix: list, detail, members, invites); admin scope also `qk.admin.teams()` |
| `invite` | `qk.teams(userId)`; admin scope also `qk.admin.invites()` |
| `knowledge` | nothing yet (hook point in `invalidationsFor`) |
| anything else | ignored, never throws |

### Scheduled tasks

- Keys: `scheduledTasks(userId)` (the list), `scheduledTaskRuns(userId, taskId)` (one task's runs; without the task id it is the
  prefix of all of them), `scheduledTaskRunFeed(userId)` (recent runs of every task, the source of the toast and the sidebar
  dot) and `scheduledTaskPreview(schedule)` (not user scoped; the server's next-three-runs for a draft schedule).
- The socket is connected on `/chat` and `/tasks` (`socketWanted` in `App.js`), so these events arrive on the Tasks page and
  moving between the two routes does not reconnect. The Tasks page lives inside the app shell, as does the run toast
  (`RunToast`), so toasts work on any shell route. On `/` (public home) and `/admin` there is no socket: the feed is
  refetched on window focus and every 15s while a run is queued or running (`ACTIVE_POLL_MS`).
- A run is announced once, when it reaches `succeeded`, `failed` or `timed_out`. The first feed load only records history.
- The dot compares finished runs with `sparky_tasks_last_seen:<userId>` in localStorage, written by the Tasks page.
- Chat list rows may carry `scheduled_task: { task_id, run_id }`; the sidebar groups those under a collapsed "Scheduled" section.

### Reconnect rule

Delivery is at-most-once. On every socket open after the first, the client arms a flag; on the `ready` frame that
follows (sent after authentication, so nothing later can be missed) it invalidates everything except `qk.models()`,
once. The open counter resets when the signed-in user changes, so a fresh login is not a reconnect. After the
server's own subscriber recovers from an outage it sends `chat_list`, `mcp_server`, `user` and `env` frames with action
`reloaded` and id null; they map to the same keys as any other action. Events may be missing, so the UI must also converge
without them: queries refetch on window focus and after 30s of staleness, and after the first reply of a new chat
the chat list is invalidated once at once and once more after 6 seconds.

## Load errors

`useLoadErrorAlert(query, describe)` raises the blocking alert only for a failed first load (once, until data arrives)
or a failed user-initiated Refresh (use the function it returns). A failing background refetch keeps stale data and
shows nothing new.

## Adding a resource

1. Add its key to `keys.js` (user-scoped keys end with the user id).
2. Add a hook in `hooks/` with `useQuery` (use `useAuth()` for `enabled`), calling a helper in `services/api.js`.
   Mutations: `useMutation`, optimistic through a pure transform if it is natural, invalidate on settle.
3. Add the resource to `invalidationsFor` in `resourceEvents.js` and a row to the table above.
4. Add cases to `resourceEvents.test.js` and `keys.test.js`.
5. Never copy the data into component state.
