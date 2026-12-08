/**
 * The only place query keys are built. Every useQuery, setQueryData and invalidation goes through
 * here, so a key can never drift between the code that reads a resource and the code that refreshes it.
 * Keys that belong to one account start with the resource name and end with the user id.
 */
export const qk = {
  /**
   * The chat lists of the user. `all` is the shared prefix (one invalidateQueries on it refreshes both
   * lists); `active` and `archived` are the two queries, so archived chats never take room in the
   * server's page of active ones.
   */
  chats: {
    all: (userId) => ['chats', userId],
    active: (userId) => ['chats', userId, 'active'],
    archived: (userId) => ['chats', userId, 'archived'],
  },
  /** Chat-scoped cache entries (reserved for per-chat queries; removed when the chat is deleted). */
  chat: (userId, chatId) => ['chat', userId, chatId],
  models: () => ['models'],
  me: () => ['me'],
  userMcpServers: (userId) => ['mcp-servers', userId],
  /** Apps (OAuth clients such as Claude) the user has connected to Sparky's MCP server. */
  oauthApps: (userId) => ['oauth-apps', userId],
  /** One pending OAuth authorization request shown on the consent screen. */
  oauthPending: (userId, requestId) => ['oauth-pending', userId, requestId],
  /** Scheduled tasks. `scheduledTaskRuns(userId)` (no task id) is the prefix of every task's run list. */
  scheduledTasks: (userId) => ['scheduled-tasks', userId],
  scheduledTaskRuns: (userId, taskId) =>
    taskId === undefined ? ['scheduled-task-runs', userId] : ['scheduled-task-runs', userId, taskId],
  scheduledTaskRunFeed: (userId) => ['scheduled-task-feed', userId],
  scheduledTaskPreview: (schedule) => ['scheduled-task-preview', schedule],
  /** The user's skills (built-in, server and their own). `skill` is one skill's text and file list. */
  skills: (userId) => ['skills', userId],
  skill: (userId, source, name) => ['skills', userId, 'item', source, name],
  /** The user's uploaded documents. */
  documents: (userId) => ['documents', userId],
  document: (userId, id) => ['documents', userId, 'item', id],
  documentCollections: (userId) => ['documents', userId, 'collections'],
  documentSearch: (userId, q, mode, k, collection, includeGenerated) => [
    'documents',
    userId,
    'search',
    q,
    mode,
    k,
    collection || null,
    Boolean(includeGenerated),
  ],
  /** Plans. `plans(userId)` is the prefix of every plan entry; `chatPlan` is the plan a chat is running. */
  plans: (userId) => ['plans', userId],
  plan: (userId, id) => ['plans', userId, 'item', id],
  planVersions: (userId, id) => ['plans', userId, 'versions', id],
  chatPlan: (userId, chatId, signature) => ['plans', userId, 'chat', chatId, signature || null],
  /** The brain map. `brain(userId)` is the prefix of the graph and every node detail. */
  brain: (userId) => ['brain', userId],
  brainGraph: (userId, params) => ['brain', userId, 'graph', params],
  brainNode: (userId, id, includeEpisodes = false, includeDocuments = false) => ['brain', userId, 'node', id, Boolean(includeEpisodes), Boolean(includeDocuments)],
  /** The blind outside view of the assistant's habits (separate from the map). */
  outsideView: (userId) => ['outside-view', userId],
  /** The runtime's per-turn grounding record of the assistant's replies. */
  grounding: (userId, days) => ['grounding', userId, days],
  /** Teams of the user; `team` entries (detail, members, invites) live under the same prefix. */
  teams: (userId) => ['teams', userId],
  team: (userId, id) => ['teams', userId, 'item', id],
  teamMembers: (userId, id) => ['teams', userId, 'members', id],
  teamInvites: (userId, id) => ['teams', userId, 'invites', id],
  /** What one team shares (under the teams prefix, so a team event refreshes it): `kind` is sharing | collections | skills | mcp. */
  teamShared: (userId, id, kind, name) => ['teams', userId, 'shared', id, kind, name || null],
  teamRoles: () => ['team-roles'],
  /** A team's audit events (under the teams prefix). */
  teamAudit: (userId, id, params) => ['teams', userId, 'audit', id, params],
  /** Public pre-login data: the invitation behind /invite/:token and the sign-up mode. */
  invitePreview: (token) => ['invite-preview', token],
  registration: () => ['registration'],
  admin: {
    teams: () => ['admin', 'teams'],
    invites: () => ['admin', 'invites'],
    settings: () => ['admin', 'settings'],
    mcpServers: () => ['admin', 'mcp-servers'],
    users: () => ['admin', 'users'],
    roles: () => ['admin', 'roles'],
    permissions: () => ['admin', 'permissions'],
    env: () => ['admin', 'env'],
    system: () => ['admin', 'system'],
    toolCache: () => ['admin', 'tool-cache'],
    skills: () => ['admin', 'skills'],
    audit: (kind, params) => ['admin', 'audit', kind, params],
    skill: (source, name) => ['admin', 'skills', 'item', source, name],
  },
};

/** Root key of the per-chat entries of one user, for removeQueries. */
export const chatEntriesKey = (userId) => ['chat', userId];
