# Security policy

## Supported versions

Sparky has no versioned releases yet. Only the latest commit on `main` is supported. Fixes land on `main`; there are no backports.

## Reporting a vulnerability

Please report vulnerabilities privately. Do not open a public issue or discussion.

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability** (or go to <https://github.com/theD1360/sparky/security/advisories/new>).
3. Describe the problem.

Useful details:

- What is affected (file, route, tool, or feature) and the commit you tested.
- Steps to reproduce, or a proof of concept.
- What an attacker gains, and what access they need first.
- Your deployment: Docker Compose or local, model provider, any MCP servers involved.
- Logs, with secrets removed.

## What to expect

Sparky is maintained by one person.

- I aim to acknowledge a report within **7 days**.
- I aim to give an assessment or a plan within **30 days**.
- Fixes for confirmed issues are prioritised by severity. I will credit you in the advisory unless you prefer not to be named.
- Please keep the report private until a fix is available or we have agreed on a date.

These are goals, not guarantees.

## Scope notes

Sparky is a self-hosted agent that can run tools and shell commands for the logged-in user.

- Shell commands, git changes and edits to sensitive files go through approval gates (see `agent/src/sparky/agent_runtime.py`). A way to bypass or silently weaken a gate is in scope.
- User- and admin-supplied MCP server URLs pass an outbound URL guard (`agent/src/services/url_guard.py`). A bypass (SSRF) is in scope.
- Memory is scoped per user. Reading or writing another user's private memory is in scope.
- Authentication, JWT handling, and cross-user access to chats, files or tasks are in scope.

Out of scope:

- Anything that needs you to approve a dangerous action in the approval prompt, or to run the agent with approvals turned off.
- Exposing Sparky to an untrusted network or the public internet. It is not designed for that: run it on a trusted machine or network, behind your own authentication and TLS.
- Prompt injection that only changes the model's wording and crosses no gate or permission boundary.
- Vulnerabilities in third-party services, models or MCP servers you connect, or in dependencies with no exploitable path in Sparky (report those upstream).
- Denial of service from a user who already has full access to the instance.
- Missing hardening headers or best-practice findings without a demonstrated impact.

## Hardening your deployment

- Keep secrets in `.env` (see `.env.example`). Never commit it.
- Set `JWT_SECRET_KEY` (at least 32 characters). If it is empty, Sparky generates one and stores it in the database.
- Set a strong `POSTGRES_PASSWORD`. The compose file falls back to a published default if you leave it unset; do not run that way.
- Do not publish the server (port 8000), UI (3000), Postgres or Redis ports to untrusted networks.
- Review every approval prompt before you accept it.
