# Roadmap

This page lists the work planned to make Sparky fit for a company deployment: many users, single sign-on, shared knowledge with permissions, and other tools reaching that knowledge safely. Nothing on this page is built yet unless it says so. Items move to the docs when they ship.

Work is grouped by stage. Within a stage the order is a suggestion, not a commitment.

## Stage 1: safe to share with a small group

| Item | What it means | Notes |
|---|---|---|
| Invite-only by default | An environment variable that sets the sign-up mode at deploy time, and invite-only as the default. | Today the `registration_mode` admin setting can already switch sign-up to invite only. Registration is open by default and the first account becomes admin. |
| Authenticated WebSocket only | Refuse a WebSocket connection that names a `user_id` without a valid token. | The README warns about this today. |
| Secure defaults | Ship the [hardening](../operations/hardening.md) settings as the defaults: no fallback database password, database and Redis ports closed in Compose, `SPARKY_PUBLIC_URL` required for anything remote. | |
| Read-only document tools on the MCP server | Add `search_documents`, `get_document` and `list_documents` to the [remote MCP server](../reference/mcp-server.md), under a new read scope (for example `knowledge:read`), with the same per-user read paths the agent uses. Decide whether `search_knowledge` replaces or joins the existing `search_memory` tool. | The document tools already exist in-process ([capabilities](../reference/capabilities.md)); the MCP server has `search_memory` but no document tools. |
| Approved model routes | Document and test enterprise model routes (Anthropic, Amazon Bedrock, Azure OpenAI) through OmniRoute or a direct LangChain provider, with a setting that limits which providers users can pick. | |

## Stage 2: ready for a company rollout

### Identity and access

| Item | What it means |
|---|---|
| Single sign-on | OIDC first, SAML second. Accounts are created on first login; local passwords can be turned off. |
| Directory groups to roles | Map identity-provider groups to server roles and to team membership. |
| SCIM provisioning | Create, update and deactivate accounts and group membership from the identity provider. Later than SSO. |
| Service accounts and API keys | Non-interactive identities for other services and agents that cannot do the OAuth consent flow, each key with its own scopes, owner, expiry and rate limit, and revocation. |

### Permissions

| Item | What it means |
|---|---|
| Finish teams and permissions | Complete the [teams design](teams-design.md): groups, per-resource grants, the sidebar team switcher, trust levels, and team plans and schedules. Team documents, skills, MCP servers and knowledge, team roles and the team audit log exist today. |
| One authorization check everywhere | Every read path (chat context, document search, Brain, past chats, remote MCP, HTTP API) goes through the same `authorize()` check, with tests that a user can never read another user's or another team's data. |
| Source permissions | For documents brought in from another system, keep that system's access list on the document and filter on it at read time. Needed only with indexed connectors (below). |
| Company knowledge apart from personal memory | A setting that makes learned knowledge private by default or team-scoped, instead of shared between all users of the server. |

### Knowledge sources

| Item | What it means |
|---|---|
| Live sources through MCP (first) | Document and test per-user OAuth MCP servers (for example Atlassian, GitLab, Microsoft 365) as the default way to reach company systems. Permissions stay with the source; nothing is copied. |
| Ingestion API | An HTTP endpoint to push documents into a team collection from scripts and pipelines, with an idempotent external id so updates replace the old version. |
| Indexed connectors (later, only where live search falls short) | Scheduled sync for chosen sources (wikis, issue trackers, code hosts, file shares): incremental refresh, pruning of deleted items, and source permissions as above. |

### Data governance

| Item | What it means |
|---|---|
| Retention and deletion | Per-server and per-team retention for chats, documents and learned knowledge; a full account deletion that removes everything a user owns. |
| Sensitive-data guard | An optional filter that detects or redacts personal and financial data before it is sent to a model or written to the knowledge graph, with an allowlist per team. |
| Encryption at rest | Document originals and stored secrets encrypted with a key from the environment or a cloud key service. |

### Audit and observability

| Item | What it means |
|---|---|
| Usage audit | Record who asked what, which documents and knowledge were used, which tools ran and what was approved, for chats, MCP and scheduled runs (today: `mcp_audit` records MCP calls and `audit_events` records admin and team changes; chat turns, document use and scheduled runs are not recorded). |
| Audit export | Structured JSON audit events that a log shipper can forward to a SIEM. |
| OpenTelemetry | Traces and metrics for turns, tool calls, model latency and worker jobs. |

### Running in the cloud

| Item | What it means |
|---|---|
| Managed services | Supported setup with a managed Postgres that has pgvector and a managed Redis. |
| Container deployment guide | A reference deployment (for example on AWS ECS or Kubernetes) with infrastructure as code, health checks and backups. |
| Scaling | Make the chat server safe to run as several instances behind a load balancer (today running turns, chat frames and approvals live in the server process); exactly one scheduler; workers that scale out safely. |

## Stage 3: quality and trust

| Item | What it means |
|---|---|
| Evaluation sets | A way to save real questions with the sources they should cite, and rerun them when the model, prompts or retrieval change, with a report of what got better or worse. |
| Answer feedback | Thumbs up or down on answers, with an optional comment, stored with the turn. |
| Admin insights | Unanswered and low-rated questions, most-used documents, documents never cited. |
| Reviewed content | Show whether a cited team document was reviewed, building on the trust levels in the [teams design](teams-design.md#trust-and-the-clean-chat-rule). |

## Related

- [Teams and permissions (design proposal)](teams-design.md)
- [Production and hardening](../operations/hardening.md)
- [Remote MCP server](../reference/mcp-server.md)
