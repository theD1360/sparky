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
  admin: {
    mcpServers: () => ['admin', 'mcp-servers'],
    users: () => ['admin', 'users'],
    env: () => ['admin', 'env'],
    system: () => ['admin', 'system'],
    toolCache: () => ['admin', 'tool-cache'],
  },
};

/** Root key of the per-chat entries of one user, for removeQueries. */
export const chatEntriesKey = (userId) => ['chat', userId];
