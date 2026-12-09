# Accounts, roles and the admin page

This page covers how accounts work (registration, the first user, login, roles, passwords), teams and invitations, what a team shares, the audit log, how admins manage users from the web UI and the command line, and what each section of the admin page does.

## Accounts

### Registration

By default registration is open: anyone who can reach the server can register at `/register` with a username, an email address and a password. The form requires at least 8 characters; the server does not check the length itself. There is no approval step or domain check. New accounts have the `user` role. An admin can switch sign-up to **invite only** (see [Sign-up mode](#sign-up-mode)).

!!! important "The first account is the administrator"
    When no user exists yet, the account that registers gets the `admin` role. Create your own account before you give anyone else the address.

A new account is created unverified. Sparky does not send verification email, and unverified accounts can log in, so the flag has no effect today.

If you do not want strangers to register, set sign-up to invite only, and keep the server on a network where only the people you want can reach it. See [Production and hardening](../operations/hardening.md).

### Login and sessions

Log in with your username or email and your password. The server returns two signed tokens:

| Token | Lifetime | Setting |
|-------|----------|---------|
| Access token | 30 minutes | `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` |
| Refresh token | 7 days | `JWT_REFRESH_TOKEN_EXPIRE_DAYS` |

The web UI refreshes the access token with the refresh token. Passwords are hashed with bcrypt (12 rounds by default, `BCRYPT_ROUNDS`). Tokens are signed with `JWT_SECRET_KEY`. Set it to a long random value; see [Production and hardening](../operations/hardening.md).

Logging out removes the tokens from your browser. The server does not keep a revocation list, so a token you copied elsewhere stays valid until it expires. Disabling or deleting an account stops it from working at once, because every request checks that the user is active.

### Change or reset a password

- **Change** your own password in the account dialog (choose your name at the bottom of the sidebar, then **Account**, then **Change password**). It asks for the current password. The API route is `POST /api/auth/change-password`.
- **Forgot password** is a stub. `POST /api/auth/forgot-password` always answers "If the email exists, a password reset link has been sent" and sends nothing (the request is still recorded in the [audit log](#audit-log)).
- **An admin can reset any password** from the admin page (Users, Edit) or the command line (below).

### Roles and permissions

A role is a named set of permissions. Two built-in site roles exist: `admin` (every permission, and it cannot be edited to have fewer) and `user` (none). Admins can create more site roles with any mix of the permissions below, and give them to users. A user's permissions are the union of the permissions of all their roles.

| Permission | Lets the holder |
|---|---|
| `users.view` | See users and their details |
| `users.manage` | Create, edit, deactivate and delete users, and assign roles |
| `roles.manage` | Create, edit and delete roles |
| `teams.manage` | Manage every team |
| `invites.manage` | Create and revoke invitations |
| `mcp.manage` | Manage the system MCP servers |
| `skills.manage` | Manage server skills |
| `settings.manage` | Change environment variables and server settings |
| `system.view` | See system information, logs and the tool cache |
| `audit.view` | See the audit log |

Team roles (`owner`, `admin`, `member`) and their `team.*` permissions apply inside each team (see [Teams](#teams)). Built-in roles cannot be deleted or renamed, and a role that users still hold cannot be deleted. The server refuses any change that would leave no active `admin`: removing the role from, deactivating or deleting the last one. The role API is `GET /api/admin/permissions` and `GET/POST/PATCH/DELETE /api/admin/roles`; `GET /api/auth/me` returns your `permissions`. Nobody, an admin included, can see or edit another user's self-model: it is private to each user (see [Brain: Forget](brain.md#forget)). A user's data is private to them: other users, admins included, cannot read their chats through the API.

## Teams

A team is a group of people with shared resources. Every member has one **team role**; the built-in team roles are `owner` (every team permission), `admin` (all except `team.delete`) and `member` (`team.documents.write`). Admins can define more team roles under **Admin, Roles**.

Open **Settings, Teams** to see your teams, create one (you become its owner) and open a team:

- **Members**: members with `team.members.manage` can add an existing user by username or email, change roles and remove members. Others see the list read-only.
- **Invitations**: members with `team.invites.manage` can create, copy once and revoke invitation links for the team. Team invitations always give the `user` site role.
- **Settings** (`team.settings.manage`): rename the team or change its description.
- **Activity** (`team.settings.manage`): who changed the team's members, invitations, documents, skills, MCP servers and knowledge (see [Audit log](#audit-log)).
- **Leave team** and **Delete team** (`team.delete`, with a confirmation).

The same limits that apply to site roles apply inside a team:

- You can only give a team role whose permissions you hold in that team.
- You can only change or remove a member whose team permissions are a subset of yours.
- Only an owner (or a holder of `teams.manage`) can give, change or remove the owner role.
- A team always keeps at least one owner. Removing, demoting or leaving as the last owner is refused (`409`); make another member an owner first.

Who may create teams is a server setting: **Everyone** (the default) or **Admins only** (needs `teams.manage`).

### What a team shares

On a team's page, the **Documents**, **Skills**, **MCP servers** and **Knowledge** tabs show what the team shares. Every member can read them. Changing them needs **team.documents.write**, **team.skills.manage** or **team.mcp.manage**. What you can see follows your membership, so joining, leaving, being removed or the team being deleted changes your documents, skills and tools straight away. Deleting a team deletes everything it shares. See [Documents](documents.md#team-documents), [Skills](skills.md#team-skills) and [Settings](settings.md#tools).

**Knowledge** holds short notes for the team. Every member can read and search them, Sparky uses them as background in members' chats (naming the team and the author), and **team.knowledge.write** adds, edits and deletes them. A note is only ever added on purpose: from this tab, or when someone with that permission asks Sparky in a live chat to "save this for the team". Sparky never adds one by itself and never copies what it privately remembers about you into one; your own private memory is not visible to your teammates. Someone who is not a member, a server admin included, cannot read the notes. If the author's account is deleted, the note stays and shows "deleted user".

## Invitations

An invitation is a link, `/invite/<token>`, that is valid until it expires (7 days by default, 30 at most), is revoked or reaches its maximum number of uses. Opening it shows who invited you and to which team. If you are signed in, **Accept invitation** joins the team with the invitation's role (nothing changes if you are already a member). If you are not, **Create an account** registers you with the invitation, and **Log in** returns you to the invitation afterwards. An invitation to the server only (no team) is for new accounts: accepting it while signed in changes nothing.

## Sign-up mode

**Admin, Settings, Sign-up** has two settings (needs `settings.manage`). On a server others can reach, prefer **Invite only**: see [Production and hardening](../operations/hardening.md#create-the-admin-account-first).

| Setting | Values |
|---------|--------|
| Registration | **Open** (default): anyone can create an account. **Invite only**: creating an account needs a valid invitation. |
| Team creation | **Everyone** (default) or **Admins only**. |

In invite-only mode the register page shows "Sign-up is by invitation" unless you arrived from an invitation link. The very first account on a new server is always allowed and becomes the admin. An account created with an invitation gets the invitation's site role (`user` by default) and joins its team. If an invitation's creator can no longer give its site role, the new account gets `user`.

## Audit log

Sparky keeps a record of who changed what: administrative actions on the server and everything people do to a team. It is for answering "who gave this person the admin role?" or "who removed that skill?", not for monitoring what people say in chats.

**What is recorded.** Each event has the time, who did it (the name is kept even after the account is deleted), the action, the thing it was done to, the team (if any), the address the request came from and a few details:

| Area | Actions |
|------|---------|
| Users | create, sign up, update (the names of the changed fields, never a password), activate, deactivate, delete, roles set, added or removed |
| Roles | create, change (renamed, permissions added or removed), delete |
| Teams | create, rename or change, delete; members added, role changed, removed or left |
| Invitations | create, revoke, use (including when an account is created with one) |
| Server settings and environment | settings changed (the setting names), environment variable changed (the variable name only) |
| MCP servers | system and team servers added, changed (the names of the changed fields), removed |
| Skills | server skills added, changed, switched on or off for everyone, deleted; team skills the same |
| Team content | collections created, renamed, deleted; documents added, moved in or out, deleted (the file name only); knowledge notes created, changed, deleted (the title only, from the web page or by Sparky on a member's request) |
| Sign-in | successful sign-in, failed sign-in (the username that was tried), sign-out, password reset requests |
| The log itself | an export of the audit log |

**What is never recorded.** Passwords, tokens, API keys, header and environment values, invitation links, and the text of notes and documents. A central filter replaces any detail whose name looks like a secret (password, token, key, header, env, text, body and similar) or whose value looks like a credential, and cuts long values. A change and its event are saved in the same database transaction, so a change that failed leaves no event. Changes made through a store with its own database access (skills, MCP servers, documents and knowledge notes) are recorded right after they succeed.

!!! note "The log is not tamper-proof"
    Events are rows in your database. Anyone with direct database access can change or delete them, and a failed attempt that never reaches the server (a wrong URL, a blocked request) is not recorded. Failed sign-ins and password reset requests are recorded for every attempt, so a busy server can produce many of them; the retention below limits the size.

**Reading it.** Admins with `audit.view` open **Admin, Audit log**:

- **Admin & team activity**: events newest first. Filter by who (name or id), action group, and a from and to date, then **Apply filters**. **Load more** shows older events. The arrow at the end of a row shows the details (ids, team, address, and the recorded details). **Export CSV** downloads the filtered view (up to 50,000 rows); the export is itself recorded.
- **MCP app calls**: the calls that apps connected through the [remote MCP server](connect-claude.md) made, with the user, app, tool, result and time, and their arguments in redacted form (long text is replaced by its length). Filter by user, tool, result and dates. These rows are kept for `SPARKY_MCP_AUDIT_RETENTION_DAYS` (90 by default).

A team's owners and admins (`team.settings.manage`) see only that team's events in the **Activity** tab of the team page. A site admin with `teams.manage` sees every team's.

**Retention.** Events are kept for 365 days by default. **Admin, Settings, Audit log** sets how many days (30 to 3650, needs `settings.manage`); older events are deleted automatically, checked about once an hour while the server runs. Export the log first if you need a longer record.

## Manage users in the web UI

Open **Admin** from the account menu (your name at the bottom of the sidebar), or press **Ctrl+Shift+A**, then choose **Users**. The Admin item shows for anyone who holds at least one site permission, and the section menu lists only the sections your permissions allow (see [The admin page](#the-admin-page)).

The table lists each user with email, roles (as chips), status (Active or Inactive) and creation date. Use **Search users** (username or email) and the **Status** and **Role** filters to narrow it. With `users.view` alone the list is read-only; the actions below need `users.manage`.

- **Create user**: username, email, password, **Roles**, **Active**, **Verified**.
- **Edit** a user: change username, email, roles, active and verified, or set a **New password** (leave it empty to keep the current one). **Roles** is a select of the existing site roles; create or change roles in the Roles section.
- **Deactivate** (asks first) stops the account from signing in and keeps its data; **Activate** reverses it.
- **Delete** a user (asks first). This removes the account, cancels their running turns and deletes their chats' saved state, their persona and their private notes.

If the server refuses a change, its message appears in the dialog or above the table: for example that you cannot grant a permission you do not have, or that the change would leave no active admin.

## Manage users on the command line

These commands talk to the database directly and need `SPARKY_DB_URL`. Inside Docker, prefix them with `docker compose exec server`.

```bash
sparky user list                      # --limit/-n N, --active-only
sparky user info <username-or-email>
sparky user set-password <username-or-email>   # prompts; or --password/-p (min 8 characters)
sparky user assign-role <username-or-email> admin   # the role must exist
```

`set-password` does not ask for the old password. Use it to recover an account.

## The admin page

The admin page is a set of sections, each at its own address: `/admin/users`, `/admin/roles`, `/admin/teams`, `/admin/invites`, `/admin/mcp`, `/admin/skills`, `/admin/settings`, `/admin/system` and `/admin/audit`. A menu on the left lists the sections (on a narrow screen it is a **Section** select above the content). Each section needs a permission, and the menu shows only the ones you have:

| Section | Needs |
|---------|-------|
| Users | `users.view` (`users.manage` to change anything) |
| Teams | `teams.manage` |
| Invites | `invites.manage` |
| Roles | `roles.manage` |
| MCP servers | `mcp.manage` |
| Skills | `skills.manage` |
| Settings (Sign-up, Audit log retention and Environment variables) | `settings.manage` |
| System (system info and tool cache) | `system.view` |
| Audit log | `audit.view` |

`/admin` opens the first section you may use. Opening the address of a section you may not use shows "No access". The built-in `admin` role has every permission.

### Teams

Every team on the server with its member count (needs `teams.manage`). **Create team** makes one (you become its owner), **Delete** removes a team after a confirmation, and **Open** shows the team's members, invitations and settings. A holder of `teams.manage` has every team permission on every team, member or not.

### Invites

Invitation links for the server (needs `invites.manage`), each with a status: **Active**, **Expired**, **Revoked** or **Used up**. **Create invitation** asks for an optional team and team role, the site role the new account gets, the expiry (1 to 30 days, default 7), a maximum number of uses and a note. The link is shown **once**, with a **Copy link** button: only a hash of the token is stored, so it cannot be shown again. **Revoke** ends an active invitation. You can only give a site role whose permissions you hold, and a team role whose permissions you hold in that team.

### MCP servers

The system catalog of tool servers. It lists each server's name, transport (stdio or remote), target and status (Enabled or Disabled). You can add, edit, delete, enable or disable a server and reload the tools of a server. A form field set depends on the transport:

| Transport | Fields |
|-----------|--------|
| Local command (stdio) | **Command**, **Arguments, one per line**, **Environment variables, one KEY=value per line** |
| Remote URL | **URL**, **Transport type**, **Bearer token** |

Both have **Name**, **Description** and **Enabled**. Changes are written to `agent/mcp.json` and applied by reloading the tools; the page announces "Tools reloaded". Remote server URLs go through the [URL guard](../operations/mcp-servers.md#the-outbound-url-guard). Secrets are shown masked.

### Roles

Lists the site roles and the team roles in two groups, each with a **Built-in** badge, a permission count and, for site roles, how many users hold it. **Create role** asks for a name, a description, a scope (**Site** or **Team**, fixed once created) and the permissions, shown as checkboxes grouped by area with a one-line description each. **Edit** changes the description and permissions, and the name of a custom role. The built-in `admin` role is shown with every permission checked and locked, and built-in roles cannot be renamed. **Delete** asks first and is unavailable (with the reason in a tooltip) for built-in roles and roles that users still hold. Refusals from the server, such as granting a permission you do not have, show in the dialog.

### Settings

The section has three parts. **Sign-up** holds the controls described in [Sign-up mode](#sign-up-mode). **Audit log** sets how long events are kept ([Audit log](#audit-log)). **Environment variables** is a list of the documented settings with their current values. Secrets show only the last four characters. You can edit a value; it applies to the running server process only and is lost on restart. Variables whose name contains `API_KEY`, `SECRET`, `PASSWORD` or `TOKEN`, and `GEMINI_API_KEY` and `DATABASE_URL`, cannot be changed here. For lasting changes edit `.env` and run `docker compose up -d server worker`.

### System

System info: Python version, platform, server uptime, memory and disk use, active sessions and connections.

Tool chain cache: the state of the per-user tool loading: whether it is initialized and the total number of servers. See [MCP servers and tool loading](../operations/mcp-servers.md).

### Users

Described above.

### Audit log

The record of admin and team changes and of MCP app calls (needs `audit.view`), described in [Audit log](#audit-log).

### Skills

The built-in skills and the **server skills** (folders in `SPARKY_SKILLS_DIR`), each with a switch **On for everyone**. See [Skills](skills.md#for-administrators) for how users see them.

- **Add server skill** has the same three tabs as a user's Add skill dialog (**Upload**, **From URL**, **Write**) and the same review screen and checks. Saving writes the folder to `SPARKY_SKILLS_DIR` in one step (a half-written skill is never visible) and the skill is **on for every user at once**. A name that already exists is refused; a name that matches a built-in skill replaces it for everyone, and the review screen says so.
- **Edit** and **Delete** are there for server skills only. Edit opens the whole `SKILL.md`; other files stay.
- The **switch** turns a built-in or server skill off for everyone, or back on. An off skill is not in any user's list and Sparky does not read it, in chats or in scheduled tasks. The setting is kept in the database (table `server_settings`, key `skills.disabled`).

If the skills folder cannot be written to (a read-only mount), saving fails with "The server skills folder cannot be written to"; the switches still work.
![The admin page with the MCP servers tab and the Add MCP server dialog](../assets/screenshots/admin-mcp.png)

## The same actions through the API

Admin routes live under `/api/admin`. They are listed in the [HTTP API reference](../reference/http-api.md#admin-apiadmin).
