# Web UI architecture

This page describes how the React web UI in `web_ui/` is organized: the folders, routing, state, API access, theming, tests and how to add things.

The UI is a Create React App project (`react-scripts` 5, React 19, MUI 7, TanStack Query 5). The package name is `chat_ui`.

## Commands

All are run in `web_ui/`.

```bash
npm install
REACT_APP_API_URL=http://localhost:8000 npm start      # dev server on port 3000
CI=true npm test -- --watchAll=false                    # unit tests (Jest, React Testing Library)
npm run build                                           # production build in web_ui/build
```

There is no `lint` script. ESLint runs inside `npm start` and `npm run build` with the `react-app` rules. The root `Makefile` builds and copies the build for the API to serve, see [Local development](../getting-started/local-development.md#serve-the-built-ui-from-the-api).

The dev server (`src/setupProxy.js`) sets the cross-origin isolation headers that speech models need. It does not proxy the API: the browser calls `REACT_APP_API_URL` directly, and the API allows the origin through CORS.

## Folders (`web_ui/src`)

| Folder | Holds |
|--------|-------|
| `pages/` | One component per route: `Home.js`, `Brain.js`, `Tasks.js`, `Admin.js`, `OAuthConsent.js`. |
| `components/auth/` | `AuthProvider`, `ProtectedRoute`, `Login`, `Register`. |
| `components/chat/` | The chat screen: `Composer`, `MessageList`, `ChatMessage`, `ToolGroup`, `ApprovalCard`, `ModelPicker`, `AutocompleteDropdown`, speech input and output, and pure helpers (`approval.js`, `groupMessages.js`, `chatHistory.js`). |
| `components/brain/` | The Brain page parts. See [Brain page internals](brain-internals.md). |
| `components/tasks/` | The Tasks page parts: `TaskList`, `TaskDialog`, `ScheduleBuilder`, `RunHistoryDrawer`, `RunToast`. |
| `components/layout/` | `Sidebar`, `ChatActionsMenu`. |
| `components/modals/` | `SettingsModal`, `HelpModal`, `UserModal`, `ConnectedAppsPane`. |
| `components/common/` | Shared pieces such as `ConfirmDialog` and the splash screen. |
| `query/` | TanStack Query client, keys, hooks and the resource event handler. See [Web UI server state](web-ui-server-state.md). |
| `services/api.js` | HTTP helpers. `apiRequest` throws an `ApiError` with `status` and `detail`. |
| `hooks/` | `useSettings` and the speech hooks (`useWhisperSTT`, `useVitsTTS`, ...). |
| `styles/` | Design tokens and the MUI theme. See [Design system](design-system.md). |
| `utils/` | Pure helpers: `brain.js`, `helpers.js`, `textUtils.js`, `draftStorage.js`, `preferredModel.js`. |
| `config.js` | Builds the API and WebSocket URLs from `REACT_APP_*`. |

Barrel files (`index.js`) in `components/*`, `pages/`, `hooks/` and `query/` re-export the public pieces.

## Routing

`src/index.js` defines the routes with React Router 6:

| Path | Page | Protection |
|------|------|------------|
| `/login`, `/register` | Login, Register | none |
| `/`, `/chat`, `/chat/:chatId` | Chat (`Home`) | signed in |
| `/tasks` | Scheduled tasks | signed in |
| `/brain` | Brain | signed in |
| `/oauth/consent` | OAuth consent | signed in |
| `/admin`, `/admin/*` | Admin | signed in and any site permission (`requireAnyPermission`) |
| `/admin/users`, `/roles`, `/teams`, `/invites`, `/mcp`, `/skills`, `/settings`, `/system`, `/audit` | Admin sections (nested routes in `pages/Admin.js`) | the section's permission, else a "No access" state |

`pages/Admin.js` is only the layout: a section menu (`components/admin/AdminNav.js`) and one routed pane per section from `components/admin/adminSections.js`, which maps each section to its permission (`users.view`, `roles.manage`, `teams.manage`, `invites.manage`, `mcp.manage`, `skills.manage`, `settings.manage`, `system.view`, `audit.view`). The Audit log section (`AuditPane`) has two tabs, admin and team events and MCP app calls, built from shared pieces in `components/admin/auditUi.js` (filter bar, expandable tables, paged list) and the cursor-paged hooks in `query/hooks/useAudit.js`; the team page reuses them for its Activity tab (`components/teams/TeamActivityTab.js`, needs `team.settings.manage`). The CSV export is fetched as a Blob and saved with `saveBlob`, because the bearer header rules out a plain link. `/admin` redirects to the first visible section. Permission checks read `user.permissions` through `utils/permissions.js` (`hasPermission`, `hasAnyPermission`) and `usePermissions()`; the sidebar item and Ctrl+Shift+A use the same check.

## State

- **Server data** (chat lists, models, the account, MCP servers, scheduled tasks, Brain, admin data) lives in TanStack Query and is kept fresh by `resource_event` frames from the WebSocket.
- **The live turn** (transcript, streaming tool frames, typing, drafts) is local state in `App.js`. This is the largest file in the UI and owns the WebSocket lifecycle.
- **Identity** (token, user) is in `AuthProvider`, stored in the browser.
- **Settings** are in `localStorage` through `useSettings` (key `sparky_settings`). Other browser keys: `sparky_preferred_model`, `sparky_brain_filters`, `sparky_brain_show_episodes`.

## WebSocket

The socket connects only on `/chat`, `/tasks` and `/brain` routes. It uses `reconnecting-websocket`, sends `connect` with the token, then `start_chat` or `switch_chat`. Frames are handled in `App.js`; resource events go to `query/resourceEvents.js`. See [WebSocket protocol](../reference/websocket.md).

## Tests

About 30 test files sit next to the code (`*.test.js`). Brain tests mock `BrainGraph3D`, because Jest does not load three.js. `src/setupTests.js` sets up Testing Library.

## Adding something

1. **A component:** put it in the matching `components/` folder, export it from that folder's `index.js` if other folders use it, and write a test beside it.
2. **A page:** add a file in `pages/`, export it from `pages/index.js`, add a `<Route>` in `src/index.js`, and wrap it in `ProtectedRoute`.
3. **A server resource:** add a function in `services/api.js`, a key in `query/keys.js`, a hook in `query/hooks/`, and an entry in `query/resourceEvents.js` if the server emits events for it.
4. **A color or size:** add a token in `styles/tokens.js`. Hex values may live only there.

Conventions: sentence case for all UI text, controls at least 44 px tall, and every interactive element has an accessible name. More in [Design system](design-system.md).
