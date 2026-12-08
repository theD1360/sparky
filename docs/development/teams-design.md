# Teams, groups and permissions: design

Status: proposal. Nothing on this page is built yet.

This page proposes how several people can share one Sparky server on purpose: teams that share documents, skills, plans, tool servers and schedules, groups inside a team, and permissions that say who may do what. It also proposes how knowing *who wrote what* lets Sparky trust some content more, which is what the narrower "clean chat" rule needs (see [Trust and the clean-chat rule](#trust-and-the-clean-chat-rule)).

## Today

| Area | How it works |
|---|---|
| Accounts | Open registration; the first account is `admin`, the rest `user`. Roles are strings on the account; only `admin` means anything. |
| Private data | Chats, documents, collections, plans, skills (yours), personal MCP servers, scheduled tasks and the self-model belong to one user. No one else can read them, admins included. |
| Shared data | Built-in and server skills, system MCP servers, and general knowledge in the knowledge graph (`user_id IS NULL`: facts learned from conversations that are not about anyone in particular). |
| Someone else at your keyboard | A **delegate chat**: someone typing from your account says they act for you. The flag is sticky per chat. Sparky then refuses to write into your store (documents, plans, skills, self-model) and treats the chat as outside content. |

Problems:

1. **No way to share on purpose.** A runbook useful to a whole team must be uploaded by each person; a skill must be added by each person or made a server skill by an admin.
2. **Delegation is a workaround.** Letting a colleague use Sparky for you means sharing your account. Sparky can only take their word for who is typing, so it has to distrust everything they say.
3. **Everything not typed by the owner is equally untrusted.** A file you wrote yourself, a teammate's reviewed runbook and a web page all count as "outside content" for the self-model. That is why the clean-chat rule has to be strict and thread-wide (item 5 on Sparky's list).

## Goals

- Teams that share resources deliberately, with roles inside the team and an audit trail.
- Real accounts for colleagues instead of delegate chats.
- Content that carries **who wrote or vouched for it**, so Sparky can tell your own words and your trusted teammates' reviewed content apart from the open web.
- Nothing becomes visible to anyone who could not see it before unless someone with the right permission shares it.

Not goals: cross-server federation, SSO/SCIM (they can come later behind the same model), and per-passage ACLs inside a document.

## Model

### Teams and membership

- A **team** has a name, members and settings. A user can be in several teams. Every user also has an implicit personal space (today's private data).
- A **membership** has a team role: `owner`, `admin`, `member` or `viewer`.
- A **group** is a named set of members inside one team (for example "On-call", "Leads"). Groups exist only to grant permissions to several people at once.

### Resources and ownership

Every shareable resource has exactly one owner: a user or a team.

| Resource | Can be team-owned | Notes |
|---|---|---|
| Document collections (and their documents) | yes | Sharing is per collection, not per document. |
| Plans | yes | A team plan's runs record which member ran it. |
| Skills | yes | Between "yours" and "server" in the layering. |
| MCP servers | yes | Team tokens are stored once and masked as today. |
| Scheduled tasks | yes | Run as a service identity of the team, with team skills and documents. |
| Chats | no | Chats stay personal. A chat can *use* team resources. |
| Self-model | no | Always per user. Never shared. |

### Permissions

Permissions are capability strings checked in one place (`authorize(user, action, resource)`):

- `team.manage` (members, groups, settings), `team.audit.read`
- `documents.read`, `documents.write`, `documents.review` (mark Sparky-written team documents reviewed), `documents.delete`
- `plans.read`, `plans.write`, `plans.approve`, `plans.run`
- `skills.read`, `skills.write`, `skills.enable`
- `tools.use`, `tools.manage` (team MCP servers)
- `schedules.manage`

Team roles carry default grants (`viewer`: read; `member`: read, write, run; `admin`: everything but deleting the team; `owner`: everything). Groups and individual members can be granted more on a specific resource (for example "On-call" may approve plans in the "Runbooks" collection). Grants never exceed the granter's own permissions.

Agent tools check the same function with the **chat owner** as the user. Sparky can never do what the person it is working for cannot.

### Trust and the clean-chat rule

Each piece of content Sparky reads gets a **trust level** from its provenance:

| Level | Examples |
|---|---|
| `owner` | What the chat owner typed; documents the owner uploaded and marked reviewed; Sparky-written documents the owner reviewed. |
| `team` | Documents in a team collection that a member with `documents.review` marked reviewed; team skills enabled by a team admin; team plans approved by someone with `plans.approve`. |
| `outside` | Web pages, MCP tool results, unreviewed uploads (anyone could have written the file), chat attachments, other users' content without a trust grant. |

A team setting (off by default) lets a team admin say "treat reviewed team content as trusted for self-model purposes".

The clean-chat rule then becomes:

- Reading `owner` content never taints.
- Reading `team` content taints only when the team setting is off. When it is on, it taints **for that turn only** (a turn-scoped gate: the next turn is clean again if it reads nothing outside).
- Reading `outside` content taints the **whole thread**, exactly as today.

Self-model writes still need the user's own typed words for `remember`, and views still need confirmation in clean chats. Only *what counts as outside* gets finer. This keeps the protection against planted text while removing the friction Sparky reported: a turn that only searched the user's own reviewed runbook no longer blocks retiring a view.

### Delegates become members

A colleague who used to type in your account becomes a member of a team you share. Their chats are their own; what they can reach is what the team shares. Delegate chats keep working for existing data, and a banner suggests inviting the person instead.

## Interfaces

### HTTP API

| Endpoint | Purpose |
|---|---|
| `GET/POST /api/teams`, `GET/PATCH/DELETE /api/teams/{id}` | Teams the caller belongs to; create; settings; delete (owner). |
| `GET/POST/PATCH/DELETE /api/teams/{id}/members` | Invite (by email or username), change role, remove. |
| `GET/POST/PATCH/DELETE /api/teams/{id}/groups` | Groups and their members. |
| `GET/PUT /api/teams/{id}/grants` | Grants on team resources to roles, groups or members. |
| `POST /api/documents/collections/{id}/share` | Move a collection to a team (keeps its documents). Same pattern for skills, plans, MCP servers, schedules. |
| `GET /api/teams/{id}/audit` | Who shared, reviewed, approved, ran or deleted what. |

Existing endpoints take an optional `team_id` and filter by `authorize`.

### Web UI

- A team switcher in the sidebar ("Personal" and each team) filters Documents, Skills, Plans and Tasks.
- Settings gets a **Teams** section: members, roles, groups, grants, the trust setting and the audit log.
- Resource menus get **Share with team…**.
- Citations, the document catalog and the Brain show whether a document is personal or from a team, and its trust level.

### Agent

- The document catalog and `search_documents` cover personal and team collections the user can read, labelled by team.
- Tools refuse with a clear message when the chat owner lacks the permission.
- The "How I work" sheet explains trust levels.

## Storage

New tables: `teams`, `team_members(team_id, user_id, role)`, `team_groups`, `team_group_members`, `grants(resource_type, resource_id, principal_type, principal_id, permission)`, `audit_events`. Resources gain `owner_type`/`owner_id` (documents through their collection). Knowledge graph rows keep `user_id`; team documents carry `team_id` in provenance and read paths add `OR team_id = ANY(:teams)`. Trust level is computed at read time from provenance (uploader, reviewer, team setting), never stored as a free-form field a document could set.

## Phases

1. **Teams and membership**: tables, API, Settings → Teams, invite flow, `authorize()` with role defaults; no sharing yet.
2. **Shared collections and skills**: share a collection or a skill with a team, team switcher, catalog and search over team documents, audit events.
3. **Trust levels and the narrower clean-chat rule**: provenance-based trust, the team trust setting, turn-scoped taint for `team` content, `owner` content never tainting; tests that outside content still taints the whole thread.
4. **Plans, MCP servers and schedules for teams**: team plans with approvers, team tool servers, team schedules with a service identity.
5. **Groups and fine-grained grants**, and retiring delegate chats.

## Open questions

| Question | Recommendation |
|---|---|
| Should the trust setting be per team or per collection? | Per team to start; per collection if teams ask for it. |
| Can admins see team content they are not members of? | No. Server admins manage accounts, not content, as today. |
| What happens to a team's resources when the last owner leaves? | Leaving is refused until someone else is owner. |
| Are personal chats that used team documents visible to the team? | No. Only the resources are shared, never chats. |
| Does a teammate's reviewed document ever count as `owner`? | No. Only the chat owner's own content is `owner`; teammates are at most `team`. |
