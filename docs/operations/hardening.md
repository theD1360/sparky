# Production and hardening

This page is a checklist for exposing Sparky beyond your own machine: what to set, what to close, and which defaults are unsafe on a shared network.

The Docker Compose file is a development setup. Its defaults favour convenience. Work through the list before anyone else can reach the server.

## Checklist

| # | Do this | Why |
|---|---------|-----|
| 1 | Set `JWT_SECRET_KEY` | Login tokens are forgeable otherwise. |
| 2 | Set a strong `POSTGRES_PASSWORD` | The fallback password is published in the repository. |
| 3 | Keep PostgreSQL, Redis and the API off the public network | They are published on all interfaces by default. |
| 4 | Put HTTPS in front and set `SPARKY_PUBLIC_URL`, `API_CORS_ORIGINS` and `SPARKY_UI_URL` | Tokens and passwords cross the network. |
| 5 | Create your admin account first | Registration is open and the first account is admin. |
| 6 | Decide about the shell: keep approvals on or turn `execute` off | An approved command is unconfined. |
| 7 | Review the remote MCP server settings | It is on by default. |
| 8 | Serve a built UI and back up PostgreSQL | The development server and a lost volume are not production. |

## 1. Set `JWT_SECRET_KEY`

`JWT_SECRET_KEY` signs access tokens, refresh tokens and password reset tokens. If it is not set, the code falls back to the literal `your-secret-key-change-in-production`. Docker Compose passes its own public default, `change-this-secret-key-in-production`, when the variable is empty or missing. Both strings are in the public repository.

With a known key, anyone can create a valid login token for any user id, and can create a password reset token that `POST /api/auth/reset-password` accepts. Treat an unset key as no authentication.

Generate a key and put it in `.env`:

```bash
openssl rand -hex 32
```

```text
JWT_SECRET_KEY=<the output>
```

Then apply it. All existing tokens become invalid and everyone logs in again.

```bash
docker compose up -d server worker
```

Also review the token lifetimes: access tokens last 30 minutes and refresh tokens 7 days (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `JWT_REFRESH_TOKEN_EXPIRE_DAYS`). Logging out does not revoke a token on the server; it only deletes it from the browser.

## 2. Database credentials

If `POSTGRES_PASSWORD` is unset, Compose uses the user `metamcp_user` with the password `m3t4mcp`. `.env.example` ships `change_this_secure_password`, which is also public. Set your own value before the first start. The password is stored in the Postgres volume on first start, so changing `.env` later does not change it. To rotate it, change it inside PostgreSQL (`ALTER USER`) and then in `.env`.

## 3. Close the ports

| Port | Default binding | What to do |
|------|-----------------|------------|
| `9433` PostgreSQL | all interfaces | Bind to loopback or remove the mapping. |
| `6379` Redis, no password | all interfaces | Bind to loopback or remove the mapping. Redis holds the command queue and pending approvals. |
| `8000` API | all interfaces | Publish it only behind your proxy. |
| `3000` UI dev server | all interfaces | Do not expose it. |
| `20128` OmniRoute | `127.0.0.1` only | Keep it that way. |

The containers reach each other over the Compose network, so the Postgres and Redis mappings are only for tools on the host. To bind them to the loopback interface, change the mappings in `docker-compose.yml` to start with `127.0.0.1:`, for example `"127.0.0.1:9433:5432"` and `"127.0.0.1:6379:6379"`. Also use a host firewall.

## 4. HTTPS and addresses

Terminate TLS in a reverse proxy in front of the API. Then:

- Set `SPARKY_PUBLIC_URL=https://<your-host>`. It is the OAuth issuer for the remote MCP server and must be HTTPS unless it is localhost.
- Set `API_CORS_ORIGINS` to the exact origin of the web UI. The default allows only `localhost:3000`.
- Set `SPARKY_UI_URL` to the UI's address.
- Run uvicorn behind the proxy with `--proxy-headers --forwarded-allow-ips=<proxy ip>`, so the real client address is used for rate limits.
- Use WebSocket support in the proxy: the chat runs over `/ws/chat`.

## 5. Registration and the first account

Registration is open. Anyone who can reach `/register` can create an account, and there is no setting to close it. Create your own account first so you get the admin role, then keep the server on a network where only the people you want can reach it. Each user is isolated from the others, but shared knowledge is visible to everyone (see [How Sparky remembers](../concepts/memory.md#privacy-model)).

## 6. The shell and the workspace

By default the agent can run shell commands (`SPARKY_AGENT_BACKEND=shell`), and each command waits for approval in the web UI (`SPARKY_APPROVE_SHELL=true`). Understand the limits:

- An approved command runs as the server's user. It starts with only `PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `USER` and `PYTHONPATH` in its environment, so it does not inherit the server's secrets that way. It is not confined to a directory, though. It can read `.env` in the mounted workspace, change files and reach the network.
- The file tools refuse `.env*`, `.git`, `mcp.json` and migrations. The shell is not subject to those rules.
- In the Compose setup the workspace `/app` is your checkout, mounted read-write.

Options, from strictest:

1. `SPARKY_AGENT_BACKEND=filesystem`: file tools only, no shell.
2. `SPARKY_AGENT_BACKEND=state`: no real files either.
3. Keep `shell` with approvals, and read every command in full before you approve.

Never set `SPARKY_APPROVE_SHELL=false` on a shared server. See [Safety](../concepts/safety.md) and [Approvals](../user-guide/approvals.md).

## 7. The remote MCP server

`/mcp` and the OAuth routes are on by default. Anyone can register an OAuth client (limited to 10 per IP per hour, 500 in total), but a client gets no access until a signed-in user approves it on the consent page. Set `SPARKY_MCP_ENABLED=false` if you do not use it. Leave `SPARKY_MCP_ADMIN_TOOLS=false` unless you need to administer Sparky from an MCP client. Tokens bind to `SPARKY_PUBLIC_URL`. See the [Remote MCP server reference](../reference/mcp-server.md#security-notes).

### The legacy WebSocket connect path

The WebSocket accepts a first frame that names a bare `user_id` and no token. The terminal client (`sparky client start`) uses it. This path has no authentication. It is marked deprecated in the code and no setting turns it off. If the WebSocket is reachable by people you do not trust, anyone who knows a user id can chat as that user. Do not expose the WebSocket to untrusted networks. Until the path is removed, restrict access to `/ws/chat` at your proxy to authenticated sessions or to trusted addresses.

## The MCP outbound URL guard

Personal and system MCP servers can be remote URLs, and the agent connects to them from the server. To stop that being used to reach internal services (a server-side request forgery), every such URL goes through one guard before it is stored and again when tools load:

- It must be `http` or `https`, with no username or password in it.
- Its host must resolve only to publicly routable addresses. Loopback, private, link-local, shared (CGNAT), multicast, reserved and unspecified addresses are refused. IPv4 addresses hidden inside IPv6 forms are checked as IPv4, and shorthand IPv4 notations are refused. A host that cannot be resolved is refused.
- The user sees one generic message, "URL is not allowed: the host must be a publicly reachable http(s) address", for every private or unresolvable address, so it cannot be used to probe internal names.
- Redirects are not followed, so a redirect cannot carry a bearer token to another host.

To allow a specific local server, list it in `SPARKY_MCP_ALLOWED_HOSTS` as `host:port` entries (the port is required, matching is exact), for example `SPARKY_MCP_ALLOWED_HOSTS=my-mcp:8080,localhost:9000`. Then run `docker compose up -d server worker`. Addresses in `169.254.0.0/16`, `fe80::/10` and cloud metadata host names can never be allowed. `SPARKY_MCP_ALLOW_PRIVATE_URLS` is retired and ignored.

Known gaps in the guard: the `fetch` tool (a local stdio server in the example config) has no outbound filter; a name that resolves to a public address when checked and to a private one when connected (DNS rebinding) is not caught; and only the URL's host is checked, not what a trusted server tells the client to do next. See the [reference](../reference/mcp-server.md#outbound-url-guard).

## 8. Build the UI and back up

- Serve a built UI (`make build-ui`, `make deploy-ui`) instead of the development server. See [Docker Compose services](docker.md#serve-a-built-ui-instead-of-the-development-server).
- Back up PostgreSQL on a schedule and keep copies off the host. See [Database, migrations and backups](database.md).
- Do not run `docker compose down -v` on a system that holds data.
- Use a secrets manager for `.env` values where you can. `.env` is ignored by git, but it is a plain file on the host and is visible to any process the agent runs.

## Reporting a problem

Open an issue on the [GitHub repository](https://github.com/theD1360/sparky/issues). For a security problem, do not post exploit details in a public issue; contact the maintainer through GitHub.
