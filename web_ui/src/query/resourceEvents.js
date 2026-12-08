import { qk } from './keys';

/**
 * Server push, see the `resource_event` frame:
 *   { type: 'resource_event',
 *     data: { resource, action, id, scope: 'user' | 'admin' | 'all' },
 *     user_id, chat_id: null }
 * Events carry no content, they only say what to refetch. Delivery is at-most-once, so the client also
 * invalidates everything after each WebSocket reconnect (see App.js).
 */

export const RESOURCES = ['chat', 'chat_list', 'mcp_server', 'user', 'env', 'tool_cache', 'knowledge', 'oauth_app', 'scheduled_task', 'scheduled_task_run', 'team', 'team_member', 'invite', 'team_collection', 'team_skill', 'team_mcp_server', 'team_knowledge'];
export const ACTIONS = ['created', 'updated', 'deleted', 'archived', 'unarchived', 'reloaded'];

/** A burst of `knowledge` events (one chat can write many facts) refetches the brain map once. */
export const BRAIN_REFETCH_DEBOUNCE_MS = 1000;
const brainTimers = new WeakMap();
function invalidateBrainSoon(queryClient, queryKey) {
  clearTimeout(brainTimers.get(queryClient));
  brainTimers.set(
    queryClient,
    setTimeout(() => {
      brainTimers.delete(queryClient);
      queryClient.invalidateQueries({ queryKey });
    }, BRAIN_REFETCH_DEBOUNCE_MS)
  );
}

/** Drop a debounced brain refetch that has not fired yet (the cache was cleared: sign-out or account change). */
export function cancelBrainInvalidation(queryClient) {
  clearTimeout(brainTimers.get(queryClient));
  brainTimers.delete(queryClient);
}

/** Pull the payload out of a frame (or a bare payload); null when it is not a usable event. */
function payloadOf(event) {
  if (!event || typeof event !== 'object') return null;
  const data = event.type === 'resource_event' || event.data ? event.data : event;
  if (!data || typeof data !== 'object') return null;
  if (typeof data.resource !== 'string' || typeof data.action !== 'string') return null;
  return data;
}

/**
 * Map one event to the query keys to invalidate. Pure; an unknown or malformed event gives [].
 * @param {object} event - The WebSocket frame
 * @param {{userId?: string|null}} ctx - The signed-in user (user-scoped keys need it)
 * @returns {Array<Array>} Query keys, no duplicates
 */
export function invalidationsFor(event, { userId } = {}) {
  const data = payloadOf(event);
  if (!data || !ACTIONS.includes(data.action)) return [];
  const admin = data.scope === 'admin';
  const keys = [];
  switch (data.resource) {
    case 'chat':
    case 'chat_list':
      if (userId) keys.push(qk.chats.all(userId));
      break;
    case 'mcp_server':
      if (admin) keys.push(qk.admin.mcpServers(), qk.admin.toolCache());
      else if (userId) keys.push(qk.userMcpServers(userId));
      break;
    case 'user':
      if (admin) keys.push(qk.admin.users(), qk.admin.roles());
      else keys.push(qk.me());
      break;
    case 'team':
    case 'team_member':
      // Membership and roles shape the user's teams (list, detail, members); admins also see every team.
      if (admin) keys.push(qk.admin.teams());
      if (userId) keys.push(qk.teams(userId));
      break;
    case 'invite':
      if (admin) keys.push(qk.admin.invites());
      if (userId) keys.push(qk.teams(userId));
      break;
    // Content a team shares with its members: their documents, skills or tools change under them.
    case 'team_collection':
      if (admin) keys.push(qk.admin.teams());
      if (userId) keys.push(qk.documents(userId), qk.teams(userId));
      break;
    case 'team_skill':
      if (userId) keys.push(qk.skills(userId), qk.teams(userId));
      break;
    case 'team_mcp_server':
      if (userId) keys.push(qk.userMcpServers(userId), qk.teams(userId));
      break;
    case 'team_knowledge':
      // A team's notes: its Knowledge tab, and the brain map and search that show them.
      if (userId) keys.push(qk.teams(userId), qk.brain(userId));
      break;
    case 'env':
      keys.push(qk.admin.env());
      break;
    case 'tool_cache':
      keys.push(qk.admin.toolCache());
      if (userId) keys.push(qk.userMcpServers(userId));
      break;
    case 'oauth_app':
      if (userId) keys.push(qk.oauthApps(userId));
      break;
    case 'scheduled_task':
      if (userId) keys.push(qk.scheduledTasks(userId), qk.scheduledTaskRunFeed(userId));
      break;
    case 'scheduled_task_run':
      // A run changed: its task's last status, the run lists, the feed, and the chat list (a run makes a chat).
      if (userId) {
        keys.push(
          qk.scheduledTasks(userId),
          qk.scheduledTaskRuns(userId),
          qk.scheduledTaskRunFeed(userId),
          qk.chats.all(userId)
        );
      }
      break;
    case 'knowledge':
      // The brain map (graph and node details) shows the knowledge graph.
      if (userId) keys.push(qk.brain(userId));
      break;
    default:
      break;
  }
  return keys;
}

/**
 * Invalidate what an event says is stale. A deleted chat also loses its cached per-chat entries.
 * Never throws: a bad event is ignored.
 * @returns {Array<Array>} The keys invalidated (handy for tests)
 */
export function applyResourceEvent(queryClient, event, ctx = {}) {
  try {
    const data = payloadOf(event);
    const keys = invalidationsFor(event, ctx);
    if (data && data.resource === 'chat' && data.action === 'deleted' && data.id && ctx.userId) {
      queryClient.removeQueries({ queryKey: qk.chat(ctx.userId, data.id) });
      [qk.chats.active(ctx.userId), qk.chats.archived(ctx.userId)].forEach((queryKey) =>
        queryClient.setQueryData(queryKey, (prev) =>
          Array.isArray(prev) ? prev.filter((c) => c.chat_id !== data.id) : prev
        )
      );
    }
    const brain = data && data.resource === 'knowledge';
    keys.forEach((queryKey) => (brain ? invalidateBrainSoon(queryClient, queryKey) : queryClient.invalidateQueries({ queryKey })));
    return keys;
  } catch (error) {
    return [];
  }
}
