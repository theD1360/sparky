# HTTP API reference

This page lists every HTTP route the chat server serves, with its authentication and purpose, and gives request and response shapes for the main ones.

The WebSocket is described on [WebSocket protocol](websocket.md). The remote MCP tools are on [Remote MCP server](mcp-server.md).

The server is FastAPI, so it also serves its own interactive description at `/docs` (Swagger UI) and `/openapi.json` on the API port, for example `http://localhost:8000/docs`. Those are generated from the code and are the authority for field details.

## Conventions

- **Base address:** `http://localhost:8000` with Docker Compose.
- **Authentication:** send `Authorization: Bearer <access token>`. Get a token from `POST /api/auth/login`. Routes marked *none* need no token. Routes marked *admin* need a token of a user whose roles grant the matching site permission (the `admin` role has all of them).
- **Errors:** a JSON body `{"detail": "..."}` with a status code. A resource that belongs to someone else is a `404`, not a `403`, for chats, scheduled tasks, Brain items and self-model items. A route that takes `{user_id}` returns `403` if it is not your own id.
- **IDs:** chat ids and node ids are strings (UUIDs).

## Health

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /health` | none | `{"status":"healthy","service":"sparky-server","startup_error":null}`. The status is `healthy` even when `startup_error` holds a message. |

## Authentication `/api/auth`

| Method and path | Auth | Body | Response |
|-----------------|------|------|----------|
| `GET /api/auth/registration` | none | none | `{mode: "open" or "invite", first_user}`. |
| `POST /api/auth/register` | none | `{username, email, password, invite_token?}` | `201` user. The first user ever gets the `admin` role and needs no invitation. In `invite` mode a valid `invite_token` is required (`403` without one; `404` unknown token, `400` expired, revoked or used up). With a token the user gets the invitation's site role and joins its team. `400` if the username or email exists. |
| `POST /api/auth/login` | none | `{username, password}` (username or email) | `{access_token, refresh_token, token_type: "bearer"}`. `401` on a wrong password. Successful and failed attempts are recorded in the [audit log](#audit-log-apiadminaudit) (never the password). |
| `POST /api/auth/refresh` | none | `{refresh_token}` | New token pair. `401` for an invalid token or an inactive user. |
| `POST /api/auth/logout` | token | none | `{"message": "Logged out successfully"}`. Nothing is revoked on the server. |
| `GET /api/auth/me` | token | none | The current user: `id, username, email, is_active, is_verified, roles, created_at, last_login`. |
| `POST /api/auth/change-password` | token | `{current_password, new_password}` | `401` if the current password is wrong. |
| `POST /api/auth/forgot-password` | none | `{email}` | Always the same success message. Sends nothing. |
| `POST /api/auth/reset-password` | none | `{token, new_password}` | Needs a signed reset token. `400` if invalid. |

## Chats

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/user/{user_id}/chats?limit=100&offset=0&include_archived=false` | token | Your chats: `{user_id, chats: [{chat_id, chat_name, created_at, updated_at, archived, model, scheduled_task, learning_enabled, speaker, unread_count, unread}]}`. `unread_count` is the number of assistant text messages saved after the chat's `last_read_at`; `unread` is `unread_count > 0`. A chat with no `last_read_at` (every chat created before the feature) counts as read. |
| `PUT /api/user/{user_id}/chats/{chat_id}` | token | Rename. Body `{chat_name}`. |
| `PUT /api/user/{user_id}/chats/{chat_id}/model` | token | Set the chat's model. Body `{model}`. `400` if the model is not allowed. |
| `PATCH /api/user/{user_id}/chats/{chat_id}/speaker` | token | Name who is talking when it is not the account owner. Body `{"speaker": "Claude"}`; `null` or `""` clears it. The name is cleaned to one line of at most 60 characters. Returns `{chat_id, speaker}`; another user's chat id is a 404. The chat list returns `speaker` (null when the owner speaks). |
| `PATCH /api/user/{user_id}/chats/{chat_id}/learning` | token | Set "Don't learn from this chat". Body `{"enabled": false}` stops learning; `true` turns it back on. The chat list returns `learning_enabled`. |
| `POST /api/user/{user_id}/chats/{chat_id}/read` | token | Mark the chat read: `last_read_at` becomes now. Idempotent. Returns `{chat_id, read: true}`. A chat you do not own is a `404`. Leaves `updated_at` alone. |
| `DELETE /api/user/{user_id}/chats/{chat_id}/read` | token | "Mark as unread": moves `last_read_at` to just before the newest assistant message. Returns `{chat_id, read: false}`. |
| `POST /api/user/{user_id}/chats/{chat_id}/archive` and `/unarchive` | token | Archive or unarchive. |
| `DELETE /api/user/{user_id}/chats/{chat_id}` | token | Delete the chat, its saved state, uploads and the private notes learned only from it. |
| `GET /api/chats/{chat_id}/messages?limit=&offset=` | token | `{chat_id, messages: [{role, text, created_at, message_type, tool_name, tool_args, attachments, source, call_id, parent_call_id, agent, status}]}`. All messages unless `limit` is given. `source` is set for messages sent through MCP. `call_id`, `parent_call_id` and `agent` tie `tool_use`, `tool_result` and `thought` rows to the `task` call (sub-agent) that made them, as in the [WebSocket frames](websocket.md#message-types-messagetype); `status` (`success` or `error`) is set on `tool_result` rows. All four are `null` on rows saved before they were recorded. |
| `POST /api/chats/{chat_id}/attachments` | token | Attach a file to a message in one of your chats. Multipart, field `file`, at most 10 MB. Accepts documents (`txt`, `md`, `markdown`, `rst`, `csv`, `pdf`, `docx`, `pptx`, `xlsx`, `epub`), text and code files, and images (`png`, `jpg`, `jpeg`, `gif`, `webp`, `bmp`; a vision model describes them). Returns `{id, filename, status, chunks, kind, bytes, description, kept, collection_id}`. `id` is the document id; send it as the message's `file_id`. `status` is `created`, or `unchanged` when the same bytes are already stored. `kind` is `text` or `image`. `404` for a chat that is not yours, `413` over 10 MB, `415` for another file type, `422` for a file that cannot be read, `500` if it could not be stored. The file is a [Documents](#documents-apidocuments) item with `source: "chat_upload"`. |

## Models, prompts and resources

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/models` | token | `{models: [{id, display_name, description, is_default}], default}` for the model picker. |
| `GET /api/prompts` | none | `[{name, description}]` of the slash-command prompts. Descriptions are null. Empty until a toolchain is loaded. |
| `GET /api/resources` | none | `[{uri, description}]` of the `@` resources. |

## Files

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `POST /upload_file?chat_id=<id>` | token | Legacy. The web UI no longer calls it; it attaches files with `POST /api/chats/{chat_id}/attachments`. It is a wrapper over that route: the file is stored as a chat attachment and `file_id` is its document id. Multipart, field `file`, limit 10 MB. Returns `{file_id, file_name, description}`. The uploader is always the signed-in user (a `user_id` query parameter is ignored). `400` for a missing `chat_id` or filename, `404` unless the chat is currently open on your WebSocket, `413`, `415` and `422` as for attachments. |
| `GET /file_thumbnail/{file_id}?max_size=200` | none | A thumbnail of an uploaded image (a legacy `file:` id or the document id of an image attachment). |

## Documents `/api/documents`

The document library: files you upload for Sparky to search and cite. Every route needs a token and sees your own documents and collections plus those of teams you belong to (see [Team documents](../user-guide/documents.md#team-documents)); anyone else's is a `404`. The routes and what a document is are explained on [Documents](../user-guide/documents.md).

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `POST /api/documents` | token | Upload a document. Multipart, field `file` (`txt`, `md`, `markdown`, `rst`, `csv`, `pdf`, `docx`, `pptx`, `xlsx`, `epub`, at most 10 MB) and optional form field `collection_id` (empty means Unsorted). The text is parsed, split into passages, embedded and stored as a private document, and the original file is kept on disk. Returns `{id, filename, status, chunks, collection_id}`. `status` is `created`, or `unchanged` when the same bytes are already stored (the document is not moved). `404` for an unknown collection, `409` when you are at the document limit (`SPARKY_DOCUMENTS_MAX`), `413` over 10 MB, `415` for another file type, `422` for a file that cannot be read. |
| `GET /api/documents?collection_id=<id>\|unsorted&source=uploaded\|generated\|chat_upload&kind=plan` | token | Your documents: `[{id, filename, chunks, chars, uploaded_at, collection_id, stored, bytes, ext, source, reviewed, kept, chat_id, kind}]`. The filters are optional. `kind` is `"plan"` for a [plan](#plans-apiplans) (which then also has `plan_status` and `steps`) and `null` otherwise. `404` for a `collection_id` that is not yours, `422` for another `source` or `kind`. |
| `GET /api/documents/{id}` | token | One of your documents: the list fields plus `passages`, in order, each `{index, passage, heading, text}`. `passage` is `index + 1`, the section number in a citation. `404` if unknown or not yours. |
| `GET /api/documents/{id}/file` | token | The original file. Types a browser can show safely are sent inline; everything else as a download. The response carries `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`. `404` if the document is unknown, not yours, or has no stored original (`stored: false`). |
| `GET /api/documents/search?q=&k=10&mode=hybrid\|vector&collection_id=<id>\|unsorted&include_generated=false&chat_id=<id>` | token | Ranked passages of your own documents: `[{doc_id, filename, chunk_index, passage, heading, text, similarity, score, source, reviewed, kept, chat_id}]`. `q` is 1 to 500 characters, `k` is 1 to 25 (default 10) and `mode` defaults to `SPARKY_DOCUMENT_SEARCH_MODE`. Documents Sparky wrote are left out until reviewed, unless `include_generated=true`. Chat attachments are found only when kept or attached to the `chat_id` you give. `404` for a collection or chat that is not yours, `422` for a blank or invalid `q`, `k` or `mode`, `503` when embedding the query fails. |
| `PATCH /api/documents/{id}` | token | Move a document. Body `{"collection_id": "<id>"}`; `null` moves it to Unsorted. Moving into a team's collection shares the document with the team (`team.documents.write`); moving a team document back out is for its uploader only (`409` otherwise); plans and chat attachments cannot join a team collection (`422`). Team documents also list `team_id`, `team_name`, `uploader` and `owner_id`; changing or deleting one needs `team.documents.write` (`403`). Returns the document. `404` for an unknown document or collection. |
| `POST /api/documents/{id}/review` | token | Review a document Sparky wrote. Body `{"reviewed": true}`. Reviewed documents appear in search. Returns the document. `422` for any other source or for a plan (approve it with `POST /api/plans/{id}/approve`), `404` if unknown. |
| `POST /api/documents/{id}/keep` | token | Keep or un-keep a chat attachment. Body `{"kept": true}`, and optionally `"collection_id"` (`null` is Unsorted), which also files it. Returns the document. `422` for any other source, `404` if unknown. |
| `DELETE /api/documents/{id}` | token | Delete the document, its passages and its stored original. Returns `{deleted: true, id}`. `404` if unknown or not yours. |
| `GET /api/documents/collections` | token | Your collections and your teams' collections: `[{id, name, documents, created_at, team_id, team_name}]` (`team_id` is `null` for yours). |
| `POST /api/documents/collections` | token | Create a collection. Body `{name, team_id?}`; with `team_id` it is the team's collection and needs `team.documents.write` there (`403`). 1 to 60 characters on one line. Names are unique per user (or per team), ignoring case. Returns the collection. `409` if the name exists or is `Unsorted` (reserved), `422` for an invalid name. |
| `PATCH /api/documents/collections/{id}` | token | Rename. Body `{name}`, same rules. Returns the collection. `404` if unknown, `409`, `422` as for create. |
| `DELETE /api/documents/collections/{id}` | token | Delete the collection. Its documents move to Unsorted; a team's collection is deleted together with its documents and their original files (`team.documents.write`) and returns `documents_deleted` instead of `moved`. Returns `{deleted: true, id, moved}`, where `moved` is the number of documents moved. `404` if unknown. |

`source` is `uploaded` (from `POST /api/documents`), `generated` (written by Sparky with its `save_document` tool) or `chat_upload` (attached to a message). The API cannot set it. The size limit is checked from the `Content-Length` header before the body is read, so an oversized upload is a `413` without being parsed. A chunked request with no `Content-Length` is only caught after it is read, so put a body-size limit on any reverse proxy.

## Skills `/api/skills`

Agent Skills (see [Skills](../user-guide/skills.md)). Every route needs a token and sees only your own skills; someone else's skill, an unknown skill and an unknown source are all a `404`. `{source}` is `built-in`, `server`, `team` or `user`. A `team` skill also has `team_id`, `team_name` and `conflict_with` (when two of your teams have the same name, the team whose name comes first alphabetically wins and `conflict_with` names it on the other); `GET /api/skills/team/{name}` takes `?team_id=`. Team skills are switched on by the team, not per member (`PATCH` on a team skill is a `422`). Precedence: yours, then team, then server, then built-in.

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/skills` | token | Every skill you can see, built-in, server and yours: `[{name, description, source, enabled, in_prompt, overridden_by, refused, files, bytes, ...}]`. `enabled` is your own switch. `in_prompt` says Sparky sees it in its skill list; `overridden_by` is the source of the skill that replaces it for you (or `null`); `refused` marks a skill of yours that an admin does not let replace a built-in or server skill. A skill an admin turned off for everyone is not listed. Your own skills also have `origin` (`upload`, `url`, `editor`, `sparky`), `source_ref` (the file name; the URL and `@<commit>` for `url`; the chat id for a draft by Sparky), `allow_unattended` (scheduled runs may use it), `version` and `updated_at`. |
| `GET /api/skills/{source}/{name}` | token | The list item plus `skill_md` (the text of `SKILL.md`) and `file_list` (`[{path, size}]`). |
| `GET /api/skills/{source}/{name}/files/{path}` | token | One file of the skill. Text is sent as `text/plain` and images with their type, with `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`. `404` for a path outside the skill. |
| `POST /api/skills/import` | token | A preview; nothing is saved. Multipart, field `file` (`.zip`, `.skill` or `SKILL.md`, at most 10 MB), JSON `{url, path?}` to fetch from a URL, or JSON `{name, description, body, files?}` from the editor (`files` is `{path: text}`). The `url` is a GitHub repository, `…/tree/<ref>/<folder>` or `…/blob/<ref>/<file>` link, or a direct `https` link to a `.zip` or `.skill` file. Every request and redirect goes through the [outbound URL guard](../operations/mcp-servers.md#the-outbound-url-guard) (public `https` only), with timeouts and the 10 MB cap; a GitHub ref is resolved to a commit and that commit is downloaded. Returns `{name, description, skill_md, files, warnings, source, source_ref, total_bytes, replaces, exists, pinned_url}`: `replaces` is the built-in or server skill the new one would replace for you, `exists` says you already have the name; for a URL `source` is `url`, `source_ref` is the canonical URL plus `@<commit>` and `pinned_url` fetches the same version again. A URL with several skills is a `422` whose body is `{detail, candidates}` (folders inside the archive, `""` for its root): send one back as `path`. `422` with the reason for an invalid skill (frontmatter, name, size or count limits, a symlink, an unsafe path, an encrypted or damaged archive, more than one skill), `413` over 10 MB. |
| `POST /api/skills` | token | Save a reviewed skill, switched off. Send the same body as the import (for a URL: `{url: pinned_url, path?, expect_ref: source_ref}`; the save is a `422` when the URL now serves another version than `expect_ref`). Validated again. `201` with the list item; `409` when you already have the name, or an admin does not allow replacing a built-in or server skill; `422` and `413` as for the import. |
| `PUT /api/skills/user/{name}` | token | Edit one of your skills (a new `version`). JSON `{skill_md}` (the whole file) or `{description, body}`, and optionally `files` (`{path: text}`; `null` deletes a supporting file). The name cannot change (`422`). With JSON `{url, path?, expect_ref?}` instead, a skill imported from a URL is updated from it: the new version replaces the old one, `source_ref` changes and the skill is **switched off** until reviewed (`422` when the URL serves a differently named skill, `422` with `candidates` as for the import). Returns the item with its text. |
| `PATCH /api/skills/{source}/{name}` | token | `{enabled?, allow_unattended?}` for you. For a built-in or server skill `enabled` is your own preference. `allow_unattended` is only for your own skills (`422` otherwise). `409` when turning a skill on would pass `SPARKY_SKILLS_MAX`. Returns the item. |
| `DELETE /api/skills/user/{name}` | token | Delete one of your skills and its files. Returns `{deleted: true, name}`. |

The agent re-reads skills at the start of every turn, so a change applies from your next message in every chat. Uploads are read in memory: symlinks, paths that leave the folder and archives that unpack to more than 5 MB are refused. As for documents, the upload size is checked from `Content-Length` before the body is parsed.

Skills written by Sparky's `draft_skill` tool are in the same list (`origin: "sparky"`, `source_ref` = the chat id, `enabled: false`). Server-wide skill management is under [Admin](#admin-apiadmin): `/api/admin/skills`.

## Plans `/api/plans`

A plan is a [document](#documents-apidocuments) of kind `plan` that Sparky saved with `save_plan`. Every route needs a token and sees only your own plans; anyone else's, an unknown id and a document that is not a plan are a `404`. How plans work is on [Plans](../user-guide/plans.md).

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/plans?chat_id=<id>` | token | Your plans, newest first: `[{id, name, title, goal, status, reviewed, collection_id, created_at, chat_id, active_chat_id, steps, step_counts}]`. `status` is `draft`, `approved`, `in_progress`, `done` or `abandoned`. Each step is `{id, text, status, note, updated_at}` with `status` `pending`, `in_progress`, `completed` or `skipped`. `step_counts` is `{total, pending, in_progress, completed, skipped}`. With `chat_id`, only the plan that chat is running now. |
| `GET /api/plans/{id}` | token | One plan: the list fields plus `text` (its markdown), `chats` (`[{chat_id, started_at, ended_at, note, unattended}]`, the chats that ran it; `unattended` is true for a scheduled run), the editable `approach`, `risks` and `success_criteria`, `log` (the run log, newest first, at most 100 entries: `[{step_id, step, note, status, chat_id, at}]`; `step` is the step's current text, empty when the step was dropped; `status` is `completed`, `skipped`, `in_progress` or empty; notes are plain text written by Sparky with `note_plan_step`, a step's latest one is also its `note`), and where it sits in its history (see below). The id of any version works: an older one answers with that version as it was. |
| `GET /api/plans/{id}/versions` | token | The versions of the plan, newest first: `[{id, version, created_at, author, status, step_count, title, note, is_latest, proposal}]`. `version` is `1` for the first and `null` for a proposed change nobody approved yet (`proposal: true`). `author` is `user` or `sparky`. `status` is `superseded` for a version a newer one replaced (its status when it was replaced is in `status_at_replacement` on `GET /api/plans/{id}`); an older version is read-only, so approve, abandon and `PUT` on it answer `409`. Any version id of the plan will do. |
| `PUT /api/plans/{id}` | token | Edit the plan. `id` must be its latest version (`409` otherwise, and for an abandoned plan). Body `{steps: [{id?, text}], title?, goal?, approach?, risks?, success_criteria?, note?}`: `steps` is the whole new list, an omitted field is unchanged and an empty string clears `approach`, `risks` or `success_criteria`. A step with the `id` of an existing step keeps its status and note; one without an id is matched to an old step by text, then by position when the wording is similar, and otherwise starts pending; old steps nothing matches are dropped. Makes a NEW version (new document, passages and embeddings) that becomes the plan at once, with the plan status carried over, and returns it like `GET`. A body that changes nothing returns the plan unchanged. `422` for invalid fields (the limits of `save_plan`), `404` for another user's plan. A proposed change waiting on the old version is deleted. |
| `POST /api/plans/{id}/approve` | token | A draft becomes `approved` and the document `reviewed`, so Sparky searches and cites it. Approving an approved or running plan changes nothing. `409` for an abandoned or finished plan, or a superseded version. Returns the plan. The id of a **proposed change** (a draft version made by `update_plan_text`) makes it the plan's current version instead: the plan status, the active chat and every step's state carry over by step id, so a run goes on. `409` when the plan changed since it was proposed. |
| `POST /api/plans/{id}/abandon` | token | Stop a plan, whatever its status but `done`. It stays in your documents, marked abandoned. `409` for a finished plan or a superseded version. Returns the plan. |

The history fields of a plan (`GET`, and the result of `PUT`): `plan_id` (stable: the first version's id), `version` and `version_count`, `latest_id`, `is_latest`, `previous_version_id`, `author` (`user` or `sparky`), `note`, `proposal` (`{id, author, note, created_at, title}` of a proposed change waiting on this version, or `null`) and `proposed_for` (on a proposed change: the id of the version it would replace, else `null`). Only the latest version of a plan is listed by `GET /api/plans` and `GET /api/documents`, found by `search_documents` and run. A proposed change is not listed or searched either.

There is no endpoint that starts a run: a plan runs in a chat, from `/execute-plan <name or id>` (the web UI's **Run** buttons send it), or from a [scheduled task](scheduled-tasks-api.md) whose prompt is that command. To discard a draft or a proposed change, delete it with `DELETE /api/documents/{id}`; deleting a plan's latest version deletes every version of it.

## Personal MCP servers `/api/user/{user_id}/mcp`

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/user/{user_id}/mcp/servers` | token | `{system, extra, builtin_tools}`: the read-only system servers and your servers (secrets masked). Each server also has `status` (`connected`, `failed` or `not_loaded`), `error` and `tools` (`[{name, description}]`) from the last load of your tools; this call never loads them. `builtin_tools` lists Sparky's own tools. |
| `POST /api/user/{user_id}/mcp/servers` | token | Add a server. Body `{name, url, type?, transport?, headers?, bearerToken?, description?}`. `201`. `400` for an invalid or disallowed URL, `409` if the name exists. Remote URL only. |
| `PUT /api/user/{user_id}/mcp/servers/{name}` | token | Replace a server's definition. `bearerToken` omitted or masked keeps the stored token (same origin only), `""` removes it, any other value replaces it. |
| `DELETE /api/user/{user_id}/mcp/servers/{name}` | token | Remove a server. |
| `POST /api/user/{user_id}/mcp/reload` | token | Rebuild your toolchain. Returns `{success, tools_loaded}`. |
| `POST /api/user/{user_id}/mcp/test` | token | Try a server definition without saving it. Body as for adding, plus optional `server_name` to reuse that saved server's token when `bearerToken` is omitted or masked. `200` `{ok, tools, error}` (10 s timeout); `422` for an invalid or disallowed URL, `404` for an unknown `server_name`. |

## Brain and self-model

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/brain/graph?namespaces=domain,persona,self&limit=1500&include_episodes=false&include_documents=false` | token | `{nodes, links, stats, generated_at}`. `limit` is clamped to 1 to 5000. `400` for an unknown namespace. `include_documents=true` adds the documents you can read (your personal ones and your current teams', with `team_id`/`team_name`) as `document` nodes, outside `limit`, with computed `similar` links; never passages or text. |
| `GET /api/brain/node/{id}` | token | `{node, neighbors, can_forget}`. `404` if unknown or not visible to you. With `include_documents=true` a document you can read resolves too (adding a `document` object, its similar neighbours in `neighbors`), and readable documents count as similar neighbours of other nodes. |
| `DELETE /api/brain/node/{id}` | token | Forget an item. `204`, allowed when `can_forget` is true. |
| `GET /api/self-model` | token | Your own self-model items, `{active, pending}`, each with its id, type, label, summary and evidence count. Never another user's. |
| `DELETE /api/self-model/{id}` | token | Remove one of your own self-model items. `404` for anyone else's. |

Entities come back as nodes with `type: "entity"` and a `kind`; the node detail adds `aliases` and lists the notes about the entity as neighbors. `DELETE` on an entity removes it and its `ABOUT` links, not the notes. The shapes and rules are in [The knowledge graph](../concepts/knowledge-graph.md#brain-map-api).

## Scheduled tasks

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/scheduled-tasks`, `POST /api/scheduled-tasks` | token | List and create. |
| `GET`, `PATCH`, `DELETE /api/scheduled-tasks/{id}` | token | Read, change, delete. |
| `POST /api/scheduled-tasks/{id}/run` | token | Run now. `202 {run_id}`. `409` if a run is active. |
| `POST /api/scheduled-tasks/{id}/pause` and `/resume` | token | Pause and resume. |
| `GET /api/scheduled-tasks/{id}/runs` | token | Run history. |
| `GET /api/scheduled-task-runs` | token | All your runs. |
| `POST /api/scheduled-tasks/preview` | token | The next three run times for a schedule. |

Shapes: [Scheduled tasks API](scheduled-tasks-api.md#http-api).

## OAuth apps (for the consent page and Connected apps)

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/oauth/pending/{id}` | token | A connection request waiting for your approval. |
| `POST /api/oauth/pending/{id}/approve` | token | Approve with `{scopes: [...]}`. Returns `{redirect_url}`. |
| `POST /api/oauth/pending/{id}/deny` | token | Deny. Returns `{redirect_url}` with `error=access_denied`. |
| `GET /api/oauth/apps` | token | Apps you connected. |
| `DELETE /api/oauth/apps/{client_id}` | token | Revoke an app. |

## Remote MCP server and OAuth (mounted at the root)

Served when `SPARKY_MCP_ENABLED=true`. The OAuth routes are standard (RFC 8414, RFC 9728, RFC 7591, PKCE).

| Path | Purpose |
|------|---------|
| `POST /mcp` | The MCP endpoint (streamable HTTP, stateless). Needs an MCP access token. |
| `GET /.well-known/oauth-authorization-server` | Authorization server metadata. |
| `GET /.well-known/oauth-protected-resource/mcp` | Protected resource metadata. |
| `GET /authorize`, `POST /token`, `POST /register` | OAuth authorization, token and dynamic client registration. |

See [Remote MCP server](mcp-server.md).

## Admin `/api/admin`

Each route needs a site permission: MCP routes `mcp.manage`; env `settings.manage`; system and tool cache `system.view`; skills `skills.manage`; users `users.view` (reads) or `users.manage` (writes); roles `roles.manage`; teams `teams.manage`; invitations `invites.manage`; settings `settings.manage`; audit `audit.view`. A missing permission is `403`. Every change made through these routes is recorded in the [audit log](#audit-log-apiadminaudit).

| Method and path | Purpose |
|-----------------|---------|
| `GET /api/admin/mcp/servers` | List system MCP servers (`agent/mcp.json`). |
| `POST /api/admin/mcp/servers` | Add one. `201`. |
| `PUT /api/admin/mcp/servers/{name}` | Replace a definition. |
| `PATCH /api/admin/mcp/servers/{name}/disabled` | Enable or disable. |
| `DELETE /api/admin/mcp/servers/{name}` | Remove. |
| `POST /api/admin/mcp/reload` | Reload all tools. |
| `POST /api/admin/servers/{name}/reload` | Reload one server. |
| `GET /api/admin/tool_cache_status` | `{success, cache_initialized, servers, total_servers}`. |
| `GET /api/admin/env` | The documented environment variables, secrets masked. |
| `PUT /api/admin/env/{key}` | Set a variable for the running process. `403` for secrets. Not persistent. |
| `GET /api/admin/system` | Python version, platform, uptime, memory, disk, sessions. |

### Skills `/api/admin/skills`

Server skills (folders in `SPARKY_SKILLS_DIR`) and the server-wide switches. `{source}` is `built-in` or `server`. Validation and limits are those of [`/api/skills`](#skills-apiskills); a `url` import and its `422` with `candidates` work the same.

| Endpoint | Purpose |
|----------|---------|
| `GET /api/admin/skills` | Every built-in and server skill: `[{name, description, source, enabled, files, bytes, overrides}]`. `enabled` is the setting **for everyone**; a skill that is off is still listed here. `overrides` is `built-in` for a server skill that replaces a built-in one. |
| `GET /api/admin/skills/{source}/{name}` | The item plus `skill_md` and `file_list`, on or off. `GET …/files/{path}` returns one file. |
| `POST /api/admin/skills/import` | A preview of a server skill from a multipart `file`, JSON `{url, path?}` or the editor's fields. Saves nothing. `exists` says a server skill has the name; `replaces` is `built-in` when it would replace a built-in skill. |
| `POST /api/admin/skills` | Save it to `SPARKY_SKILLS_DIR` (written atomically). **On for every user at once.** `201`; `409` when a server skill has the name; `500` when the folder cannot be written. |
| `PUT /api/admin/skills/server/{name}` | Replace a server skill: `{skill_md}` or `{description, body}`, optionally `files` (`null` deletes one), or `{url, path?, expect_ref?}`. The name cannot change. |
| `PATCH /api/admin/skills/{source}/{name}` | `{enabled}`: turn a built-in or server skill on or off for everyone (stored in `server_settings`). |
| `DELETE /api/admin/skills/server/{name}` | Delete a server skill's folder. Built-in skills answer `422`. |

### Users `/api/admin/users`

| Method and path | Purpose |
|-----------------|---------|
| `GET /api/admin/users` | List users. |
| `POST /api/admin/users` | Create a user. Body `{username, email, password, is_active, is_verified, roles}`. `201`. |
| `GET /api/admin/users/{user_id}` | One user. |
| `PUT /api/admin/users/{user_id}` | Change `username`, `email`, `password`, `is_active`, `is_verified`. |
| `DELETE /api/admin/users/{user_id}` | Delete a user and purge their chat state, persona and private notes. |
| `POST /api/admin/users/{user_id}/roles` | Add a role. Body `{role}`. `201`. |
| `PUT /api/admin/users/{user_id}/roles` | Replace the user's site roles in one transaction. Body `{roles: [...]}`; returns `{user_id, roles}`. Every name must be an existing site role (`400`); the actor needs reach over the user and over every role added or removed (`403`); removing `admin` from the last active admin is a `409`. Nothing changes if any check fails. |
| `DELETE /api/admin/users/{user_id}/roles/{role}` | Remove a role. |

Role assignment needs an existing site role (`400` otherwise). Removing the `admin` role from, deactivating or deleting the last active admin is a `409`. Deleting or deactivating a user who is the last owner of a team that has other members is also a `409` naming the teams; a team whose only member is deleted goes with them.

### Roles `/api/admin/roles`

| Method and path | Purpose |
|-----------------|---------|
| `GET /api/admin/permissions` | The permission catalog: `{permissions: [{name, scope, description}]}`. |
| `GET /api/admin/roles` | `{roles: [{id, name, description, scope, builtin, permissions, user_count}]}`; optional `?scope=site\|team`. Needs `roles.manage` or `users.view` (read-only for the latter). |
| `POST /api/admin/roles` | `{name, description?, scope?, permissions}`. `201`; `400` for an unknown permission or one of the wrong scope; `409` for a duplicate name. |
| `PATCH /api/admin/roles/{id}` | Change `name`, `description`, `permissions`. Built-in roles cannot be renamed, and `admin` always keeps every permission. |
| `DELETE /api/admin/roles/{id}` | `409` for a built-in role or one that users still hold. |

### Teams `/api/teams`

Team permissions come from the member's team role; a holder of the site permission `teams.manage` has all of them everywhere. A team you cannot see is a `404`.

| Method and path | Needs | Purpose |
|-----------------|-------|---------|
| `GET /api/teams` | token | `{teams: [{id, name, slug, description, member_count, my_role, my_permissions}]}`: your teams. |
| `POST /api/teams` | token (`teams.manage` when the `team_creation` setting is `admins`) | `{name, description?}`. `201`; you become the owner. |
| `GET /api/teams/roles` | token | `{roles: [{id, name, description, builtin, permissions}]}`: team-scope roles. |
| `GET /api/teams/{id}` | member | The team with `my_role` and `my_permissions`. |
| `PATCH /api/teams/{id}` | `team.settings.manage` | `{name?, description?}`. |
| `DELETE /api/teams/{id}` | `team.delete` | Deletes the team, its members and invitations. |
| `GET /api/teams/{id}/members` | member | `{members: [{user_id, username, role_id, role_name, joined_at, email?}]}`; `email` only for `team.members.manage`. |
| `POST /api/teams/{id}/members` | `team.members.manage` | `{user, role_id?}`: `user` is a username or email of an existing user (`404` if none, `409` if already a member). |
| `PATCH /api/teams/{id}/members/{user_id}` | `team.members.manage` | `{role_id}`. |
| `DELETE /api/teams/{id}/members/{user_id}` | `team.members.manage`, or yourself to leave | Removes the member. |
| `GET /api/teams/{id}/invites` | `team.invites.manage` | `{invites: [...]}` (never the token). |
| `POST /api/teams/{id}/invites` | `team.invites.manage` | `{team_role_id?, expires_in_days?, max_uses?, note?}`. `201` with the invite plus `token` and `link` (`/invite/<token>`), shown once. The site role is always `user`. |
| `DELETE /api/teams/{id}/invites/{invite_id}` | `team.invites.manage` | Revokes it. |

Escalation rules: `403` when the role you give has permissions you do not hold in that team, when the member you change or remove has permissions you do not hold, or when a non-owner touches the owner role. `409` when the change would leave the team without an owner (removing, demoting or leaving as the last owner).

#### Team sharing `/api/teams/{id}/...`

Any member can read; changes need the permission shown. A non-member gets `404`.

| Method and path | Needs | Purpose |
|-----------------|-------|---------|
| `GET /api/teams/{id}/sharing` | member | `{collections, documents, skills, mcp_servers}` counts: what deleting the team removes. |
| `GET /api/teams/{id}/collections` | member | The team's collections with document counts. |
| `GET /api/teams/{id}/skills`, `GET /skills/{name}`, `GET /skills/{name}/files/{path}` | member | The team's skills, one skill with its text, a file. |
| `POST /api/teams/{id}/skills/import`, `POST /skills`, `PUT`, `PATCH`, `DELETE /skills/{name}` | `team.skills.manage` | Same bodies as `/api/skills`; a saved skill starts switched off; `PATCH {enabled}` switches it for the team. |
| `GET /api/teams/{id}/mcp/servers` | member | `{servers: [...]}`; tokens and header values are always `***` (`has_bearer_token` says one exists). |
| `POST /api/teams/{id}/mcp/servers`, `PUT`/`DELETE /mcp/servers/{name}` | `team.mcp.manage` | `{name, url, description?, bearerToken?, headers?}`. Remote `https` URLs only, through the same outbound URL guard as personal servers. On update, `***` keeps the stored secret and `""` removes the token. Members get the tools as `team:<team-slug>:<name>`. |

#### Team knowledge `/api/teams/{id}/knowledge`

Notes a team shares with its members. Unlike the rest of the team routes, **only members** may use them: a non-member, a site admin included, gets `404`. Reading needs membership; changing needs `team.knowledge.write` in that team (`403`). The text is screened like other learned text (`422` for instruction-shaped text, an empty or too long title, up to 200 characters, or text, up to 2000), and a team holds at most 500 notes (`409`). Every change tells the team's members (resource event `team_knowledge`).

| Method and path | Needs | Purpose |
|-----------------|-------|---------|
| `GET /api/teams/{id}/knowledge?q=&limit=&offset=` | member | `{notes: [{id, team_id, team_name, title, text, sources, author_id, author, created_at, updated_at}], can_write}`, newest first; `q` matches title and text. `author` is `deleted user` once the author's account is gone. |
| `GET /api/teams/{id}/knowledge/{note_id}` | member | One note; `404` under another team. |
| `POST /api/teams/{id}/knowledge` | `team.knowledge.write` | `{title, text, sources?}`. `201` with the note. |
| `PUT /api/teams/{id}/knowledge/{note_id}` | `team.knowledge.write` | `{title?, text?, sources?}`. Returns the note. |
| `DELETE /api/teams/{id}/knowledge/{note_id}` | `team.knowledge.write` | `204`. |

Deleting a team (`DELETE /api/teams/{id}`) also deletes its collections, documents (and original files), skills MCP servers and knowledge notes. `GET /api/user/mcp/servers` adds a read-only `team` array.

### Invitations `/api/invites`

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `GET /api/invites/{token}` | none | `{status: "active" \| "expired" \| "revoked" \| "used_up", team_name, invited_by}`. `404` for an unknown token. |
| `POST /api/invites/{token}/accept` | token | Joins the invitation's team with its role: `{joined, already_member, team_id, team_name}`. Already a member, or a server-only invitation: nothing changes and no use is spent. `400` when it is not active. Uses are counted under a row lock, so `max_uses` cannot be exceeded. |

### Admin: teams, invitations and settings

| Method and path | Needs | Purpose |
|-----------------|-------|---------|
| `GET /api/admin/teams` | `teams.manage` | `{teams: [...]}` every team with `member_count`. |
| `GET /api/admin/invites` | `invites.manage` | `{invites: [...]}` every invitation with `status`, `uses`, `max_uses`, `expires_at`, `team_name`, `created_by_username`. |
| `POST /api/admin/invites` | `invites.manage` | `{team_id?, team_role_id?, site_role?, expires_in_days?, max_uses?, note?}`. `site_role` (default `user`) must be one you may grant (`403`); a team role must be within your permissions in that team. Returns the invite plus `token` and `link`, once. |
| `DELETE /api/admin/invites/{id}` | `invites.manage` | Revokes it. |
| `GET /api/admin/settings` | `settings.manage` | `{registration_mode: "open" \| "invite", team_creation: "everyone" \| "admins", audit_retention_days}` (default 365). |
| `PUT /api/admin/settings` | `settings.manage` | Any of the fields; `400` for another value, or for `audit_retention_days` outside 30 to 3650. Stored in `server_settings`. |

Only a SHA-256 hash of an invite token is stored. Invitation expiry is 7 days by default and at most 30.

### Audit log `/api/admin/audit`

Who changed what; see [Audit log](../user-guide/accounts-and-admin.md#audit-log) for what is recorded. Events never contain secrets, passwords, invitation links or note and document text.

| Method and path | Needs | Purpose |
|-----------------|-------|---------|
| `GET /api/admin/audit` | `audit.view` | Newest first: `{events: [{id, at, actor_id, actor_name, action, target_type, target_id, target_name, team_id, details, ip}], next_cursor}`. Filters: `actor` (user id, or part of the name), `action` (a prefix such as `team.` or `user.roles`), `target_type`, `team_id`, `from` and `to` (ISO dates or times). Paging: `limit` (1 to 200, default 50) and `before` (the previous page's `next_cursor`; `null` on the last page). `400` for a bad date or cursor. |
| `GET /api/admin/audit/export` | `audit.view` | The same filters as a CSV download (`text/csv`, at most 50,000 rows; cells that start like a spreadsheet formula are prefixed with `'`). The export is recorded. |
| `GET /api/admin/audit/mcp` | `audit.view` | The calls MCP clients made (`mcp_audit`): `{calls: [{id, at, user_id, user_name, client_id, tool, scope, args, ok, error, chat_id, duration_ms}], next_cursor}`. Filters `user`, `tool` (prefix), `client_id`, `ok`, `from`, `to`; same paging. `args` are redacted. |
| `GET /api/teams/{id}/audit` | `team.settings.manage` in that team (or `teams.manage`) | Only that team's events, same shape, filters `actor`, `action`, `from`, `to` and paging. `403` for a member without the permission, `404` for a team you cannot see. |

Action names: `user.create`, `user.register`, `user.update`, `user.activate`, `user.deactivate`, `user.delete`, `user.roles.set`, `user.roles.add`, `user.roles.remove`; `role.create`, `role.update`, `role.delete`; `team.create`, `team.rename`, `team.update`, `team.delete`, `team.member.add`, `team.member.role`, `team.member.remove`, `team.member.leave`; `invite.create`, `invite.revoke`, `invite.redeem`; `settings.update`, `env.update`; `mcp.server.create`, `mcp.server.update`, `mcp.server.delete`; `skill.create`, `skill.update`, `skill.enable`, `skill.disable`, `skill.delete`; `team.skill.*`, `team.mcp.create`, `team.mcp.update`, `team.mcp.delete`, `team.collection.create`, `team.collection.rename`, `team.collection.delete`, `team.document.create`, `team.document.move`, `team.document.delete`, `team.knowledge.create`, `team.knowledge.update`, `team.knowledge.delete`; `auth.login`, `auth.login.failed`, `auth.logout`, `auth.password_reset.request`, `auth.password_reset`; `audit.export`. Events older than `audit_retention_days` are deleted automatically.

## WebSocket and the web UI

| Path | Purpose |
|------|---------|
| `/ws/chat` | The chat WebSocket. See [WebSocket protocol](websocket.md). |
| `/`, `/{path}`, `/static`, `/manifest.json`, `/robots.txt`, `/favicon.ico` | The built web UI as a single-page app, when `agent/src/client/web_ui` exists. |
