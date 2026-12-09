# Production and hardening

This page is a checklist for exposing Sparky beyond your own machine: what to set, what to close, and which defaults are unsafe on a shared network.

The Docker Compose file is a development setup. Its defaults favor convenience. Work through the list before anyone else can reach the server.

## Checklist

| # | Do this | Why |
|---|---------|-----|
| 1 | Set `JWT_SECRET_KEY` | You control the secret that signs logins, and it survives a database reset. |
| 2 | Set a strong `POSTGRES_PASSWORD` | The fallback password is published in the repository. |
| 3 | Keep PostgreSQL, Redis and the API off the public network | They are published on all interfaces by default. |
| 4 | Put HTTPS in front and set `SPARKY_PUBLIC_URL`, `API_CORS_ORIGINS` and `SPARKY_UI_URL` | Tokens and passwords cross the network. |
| 5 | Create your admin account first | Registration is open and the first account is admin. |
| 6 | Decide about the shell: keep approvals on or turn `execute` off | An approved command is unconfined. |
| 7 | Review the remote MCP server settings | It is on by default. |
| 8 | Serve a built UI and back up PostgreSQL | The development server and a lost volume are not production. |
| 9 | Set sign-up to invite only and review the audit log | Open sign-up lets strangers create accounts; the log shows who changed what. |

## Set `JWT_SECRET_KEY`

`JWT_SECRET_KEY` signs access tokens, refresh tokens and password reset tokens. It must be at least 32 characters.

Sparky never signs tokens with a public default. If the variable is unset, shorter than 32 characters, or still one of the old public placeholders (`your-secret-key-change-in-production`, `change-this-secret-key-in-production`), Sparky generates a random secret once and stores it in the `app_secrets` database table. The server and all workers share that value across restarts. Sparky logs a warning that names `JWT_SECRET_KEY` and never logs the value. If neither the variable nor the database is usable, startup fails with an error.

A generated secret is safe, but you do not control it, and it is lost if you reset the database. To set your own:

1. Generate a value.

    ```bash
    openssl rand -hex 32
    ```

2. Add it to `.env`.

    ```text
    JWT_SECRET_KEY=<the output>
    ```

3. Apply it.

    ```bash
    docker compose up -d server worker
    ```

    Everyone is logged out once, because tokens signed with the old secret no longer verify.

!!! note "Upgrading from a version that had the public default"
    Tokens signed with the old public default are no longer accepted, so every user logs in again once. This is intended: anyone could forge those tokens.

Also review the token lifetimes: access tokens last 30 minutes and refresh tokens 7 days (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `JWT_REFRESH_TOKEN_EXPIRE_DAYS`). Logging out does not revoke a token on the server. It only deletes it from the browser.

## Set the database credentials

If `POSTGRES_PASSWORD` is unset, Compose uses the user `metamcp_user` with the password `m3t4mcp`. `.env.example` ships `change_this_secure_password`, which is also public. Set your own value before the first start. The password is stored in the Postgres volume on first start, so changing `.env` later does not change it. To rotate it, change it inside PostgreSQL (`ALTER USER`) and then in `.env`.

## Close the ports

| Port | Default binding | What to do |
|------|-----------------|------------|
| `9433` PostgreSQL | all interfaces | Bind to loopback or remove the mapping. |
| `6379` Redis, no password | all interfaces | Bind to loopback or remove the mapping. Redis holds the command queue and pending approvals. |
| `8000` API | all interfaces | Publish it only behind your proxy. |
| `3000` UI dev server | all interfaces | Do not expose it. |
| `20128` OmniRoute | `127.0.0.1` only | Keep it that way. |

The containers reach each other over the Compose network, so the Postgres and Redis mappings are only for tools on the host. To bind them to the loopback interface, change the mappings in `docker-compose.yml` to start with `127.0.0.1:`, for example `"127.0.0.1:9433:5432"` and `"127.0.0.1:6379:6379"`. Also use a host firewall.

## Set up HTTPS and addresses

Terminate TLS in a reverse proxy in front of the API. Then:

- Set `SPARKY_PUBLIC_URL=https://<your-host>`. It is the OAuth issuer for the remote MCP server and must be HTTPS unless it is localhost.
- Set `API_CORS_ORIGINS` to the exact origin of the web UI. The default allows only `localhost:3000`.
- Set `SPARKY_UI_URL` to the UI's address.
- Run uvicorn behind the proxy with `--proxy-headers --forwarded-allow-ips=<proxy ip>`, so the real client address is used for rate limits.
- Use WebSocket support in the proxy: the chat runs over `/ws/chat`.

## Create the admin account first

Registration is open by default: anyone who can reach `/register` can create an account. Create your own account first so you get the admin role, then in **Admin, Settings, Sign-up** set Registration to **Invite only** (the `registration_mode` server setting). **We recommend invite-only on any server others can reach.** New accounts then need an invitation link from an admin or a team manager. Invitation links expire (7 days by default, 30 at most), can be limited in uses and can be revoked; only a hash of the link is stored. Keep the server on a network where only the people you want can reach it either way. Each user is isolated from the others, but shared knowledge is visible to everyone (see [How Sparky remembers](../concepts/memory.md#privacy-model)).

## Review the audit log

Sparky records administrative and team actions (users and roles, teams and invitations, settings, MCP servers, skills, team documents and knowledge, sign-ins) in the `audit_events` table. Give `audit.view` only to people who should see who did what, and check **Admin, Audit log** after changes you did not expect. Details never include passwords, tokens, header or environment values, invitation links, or note and document text.

- **Retention:** 365 days by default; set 30 to 3650 in **Admin, Settings, Audit log**. Older events are deleted about once an hour. Export the log (CSV) first if you need to keep it longer. MCP app calls (`mcp_audit`) are kept for `SPARKY_MCP_AUDIT_RETENTION_DAYS` (90).
- **Client address:** each event stores the address the request came from. Behind a reverse proxy that is the proxy's address unless you set `SPARKY_TRUST_PROXY_HEADERS=true` so the first `X-Forwarded-For` entry is used. Set it only when the proxy overwrites that header, because otherwise a client can choose its own address.
- **Not tamper-proof:** anyone with database access can edit the table. Back it up with the rest of the database.
- **Volume:** every failed sign-in and password reset request is recorded. Rate-limit `/api/auth` at your proxy if the server is exposed.

## Decide about the shell

By default the agent can run shell commands (`SPARKY_AGENT_BACKEND=shell`), and each command waits for approval in the web UI (`SPARKY_APPROVE_SHELL=true`). Understand the limits:

- An approved command runs as the server's user. It starts with only `PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `USER` and `PYTHONPATH` in its environment, so it does not inherit the server's secrets that way. It is not confined to a directory, though. It can read `.env` in the mounted workspace, change files and reach the network.
- The file tools refuse `.env*`, `.git`, `mcp.json` and migrations. The shell is not subject to those rules.
- In the Compose setup the workspace `/app` is your checkout, mounted read-write.

Options, from strictest:

1. `SPARKY_AGENT_BACKEND=filesystem`: file tools only, no shell.
2. `SPARKY_AGENT_BACKEND=state`: no real files either.
3. Keep `shell` with approvals, and read every command in full before you approve.

Never set `SPARKY_APPROVE_SHELL=false` on a shared server. See [Safety](../concepts/safety.md) and [Approvals](../user-guide/approvals.md).

## Review the remote MCP server

`/mcp` and the OAuth routes are on by default. Anyone can register an OAuth client (limited to 10 per IP per hour, 500 in total), but a client gets no access until a signed-in user approves it on the consent page. Set `SPARKY_MCP_ENABLED=false` if you do not use it. Leave `SPARKY_MCP_ADMIN_TOOLS=false` unless you need to administer Sparky from an MCP client. Tokens bind to `SPARKY_PUBLIC_URL`. See the [Remote MCP server reference](../reference/mcp-server.md#security-notes).

### The legacy WebSocket connect path

The WebSocket still accepts a first frame that names a bare `user_id` and no token. The terminal client (`sparky client start`) uses it. This path has no authentication, the code marks it deprecated, and no setting turns it off. The server treats such a connection as the named user.

Do not expose `/ws/chat` to networks you do not trust until this path is removed. Meanwhile, at your reverse proxy, allow `/ws/chat` only from trusted addresses.

## MCP outbound URL guard

Personal and system MCP servers can be remote URLs, and the agent connects to them from the server. To stop that being used to reach internal services (a server-side request forgery), every such URL goes through one guard before it is stored and again when tools load:

- It must be `http` or `https`, with no username or password in it.
- Its host must resolve only to publicly routable addresses. Loopback, private, link-local, shared (CGNAT), multicast, reserved and unspecified addresses are refused. IPv4 addresses hidden inside IPv6 forms are checked as IPv4, and shorthand IPv4 notations are refused. A host that cannot be resolved is refused.
- The user sees one generic message, "URL is not allowed: the host must be a publicly reachable http(s) address", for every private or unresolvable address, so it cannot be used to probe internal names.
- Redirects are not followed, so a redirect cannot carry a bearer token to another host.

To allow a specific local server, list it in `SPARKY_MCP_ALLOWED_HOSTS` as `host:port` entries (the port is required, matching is exact), for example `SPARKY_MCP_ALLOWED_HOSTS=my-mcp:8080,localhost:9000`. Then run `docker compose up -d server worker`. Addresses in `169.254.0.0/16`, `fe80::/10` and cloud metadata host names can never be allowed. `SPARKY_MCP_ALLOW_PRIVATE_URLS` is retired and ignored.

Known gaps in the guard: the `fetch` tool (a local stdio server in the example config) has no outbound filter; a name that resolves to a public address when checked and to a private one when connected (DNS rebinding) is not caught; and only the URL's host is checked, not what a trusted server tells the client to do next. See the [reference](../reference/mcp-server.md#outbound-url-guard).

## Build the UI and back up

- Serve a built UI (`make build-ui`, `make deploy-ui`) instead of the development server. See [Docker Compose services](docker.md#serve-a-built-ui-instead-of-the-development-server).
- Back up PostgreSQL on a schedule and keep copies off the host. See [Database, migrations and backups](database.md).
- Do not run `docker compose down -v` on a system that holds data.
- Use a secrets manager for `.env` values where you can. `.env` is ignored by git, but it is a plain file on the host and is visible to any process the agent runs.

## Reporting a problem

Open an issue on the [GitHub repository](https://github.com/theD1360/sparky/issues). For a security problem, do not post exploit details in a public issue; contact the maintainer through GitHub.
