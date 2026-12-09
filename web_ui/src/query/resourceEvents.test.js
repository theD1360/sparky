import { QueryClient } from '@tanstack/react-query';
import { invalidationsFor, applyResourceEvent, BRAIN_REFETCH_DEBOUNCE_MS, cancelBrainInvalidation, RESOURCES, ACTIONS } from './resourceEvents';
import { qk } from './keys';

const frame = (resource, action, extra = {}) => ({
  type: 'resource_event',
  data: { resource, action, id: null, scope: 'user', ...extra },
  user_id: 'u1',
  chat_id: null,
});
const ctx = { userId: 'u1' };

describe('invalidationsFor', () => {
  test.each(ACTIONS)('chat/%s and chat_list/%s refetch the chat list', (action) => {
    expect(invalidationsFor(frame('chat', action, { id: 'c1' }), ctx)).toEqual([qk.chats.all('u1')]);
    expect(invalidationsFor(frame('chat_list', action), ctx)).toEqual([qk.chats.all('u1')]);
  });

  test.each(ACTIONS)('mcp_server/%s: user scope refetches the personal list only', (action) => {
    expect(invalidationsFor(frame('mcp_server', action, { scope: 'user' }), ctx)).toEqual([qk.userMcpServers('u1')]);
  });

  test.each(ACTIONS)('mcp_server/%s: admin scope refetches admin servers and the tool cache', (action) => {
    expect(invalidationsFor(frame('mcp_server', action, { scope: 'admin' }), ctx)).toEqual([
      qk.admin.mcpServers(),
      qk.admin.toolCache(),
    ]);
  });

  test.each(ACTIONS)('user/%s: admin scope refetches the users table, user scope the account', (action) => {
    expect(invalidationsFor(frame('user', action, { scope: 'admin' }), ctx)).toEqual([qk.admin.users(), qk.admin.roles()]);
    expect(invalidationsFor(frame('user', action, { scope: 'user' }), ctx)).toEqual([qk.me()]);
  });

  test.each(ACTIONS)('env/%s refetches the env table', (action) => {
    expect(invalidationsFor(frame('env', action, { scope: 'admin' }), ctx)).toEqual([qk.admin.env()]);
  });

  test.each(ACTIONS)('team/%s and team_member/%s refetch the user\'s teams, admins also the team list', (action) => {
    ['team', 'team_member'].forEach((resource) => {
      expect(invalidationsFor(frame(resource, action), ctx)).toEqual([qk.teams('u1')]);
      expect(invalidationsFor(frame(resource, action, { scope: 'admin' }), ctx)).toEqual([qk.admin.teams(), qk.teams('u1')]);
    });
  });

  test.each(ACTIONS)('invite/%s refetches the invitations', (action) => {
    expect(invalidationsFor(frame('invite', action, { scope: 'admin' }), ctx)).toEqual([qk.admin.invites(), qk.teams('u1')]);
    expect(invalidationsFor(frame('invite', action), ctx)).toEqual([qk.teams('u1')]);
  });

  test.each(ACTIONS)('tool_cache/%s refetches the cache status and the personal MCP list', (action) => {
    expect(invalidationsFor(frame('tool_cache', action, { scope: 'admin' }), ctx)).toEqual([
      qk.admin.toolCache(),
      qk.userMcpServers('u1'),
    ]);
  });

  test.each(ACTIONS)('oauth_app/%s refetches the connected apps', (action) => {
    expect(invalidationsFor(frame('oauth_app', action), ctx)).toEqual([qk.oauthApps('u1')]);
    expect(invalidationsFor(frame('oauth_app', action), {})).toEqual([]);
  });

  test.each(ACTIONS)('knowledge/%s refetches the brain map (graph and node details)', (action) => {
    expect(invalidationsFor(frame('knowledge', action), ctx)).toEqual([qk.brain('u1')]);
    expect(invalidationsFor(frame('knowledge', action), {})).toEqual([]);
  });

  test('a knowledge event invalidates the brain graph and node queries', () => {
    const client = new QueryClient();
    client.setQueryData(qk.brainGraph('u1', { limit: 1 }), { nodes: [] });
    client.setQueryData(qk.brainNode('u1', 'n1'), { node: {} });
    jest.useFakeTimers();
    applyResourceEvent(client, frame('knowledge', 'updated'), ctx);
    expect(client.getQueryState(qk.brainGraph('u1', { limit: 1 })).isInvalidated).toBe(false);
    jest.advanceTimersByTime(BRAIN_REFETCH_DEBOUNCE_MS);
    jest.useRealTimers();
    expect(client.getQueryState(qk.brainGraph('u1', { limit: 1 })).isInvalidated).toBe(true);
    expect(client.getQueryState(qk.brainNode('u1', 'n1')).isInvalidated).toBe(true);
  });

  test('a burst of knowledge events invalidates the brain once, after the debounce', () => {
    jest.useFakeTimers();
    const client = new QueryClient();
    const spy = jest.spyOn(client, 'invalidateQueries');
    for (let i = 0; i < 5; i += 1) {
      applyResourceEvent(client, frame('knowledge', 'created', { scope: 'all' }), ctx);
      jest.advanceTimersByTime(200);
    }
    expect(spy).not.toHaveBeenCalled();
    jest.advanceTimersByTime(BRAIN_REFETCH_DEBOUNCE_MS);
    jest.useRealTimers();
    expect(spy).toHaveBeenCalledTimes(1);
  });

  test('scope "all" is treated like "user" for knowledge events', () => {
    expect(invalidationsFor(frame('knowledge', 'reloaded', { scope: 'all', id: null }), ctx)).toEqual([qk.brain('u1')]);
  });

  test.each(ACTIONS)('scheduled_task/%s refetches tasks and the run feed', (action) => {
    expect(invalidationsFor(frame('scheduled_task', action, { id: 't1' }), ctx)).toEqual([
      qk.scheduledTasks('u1'),
      qk.scheduledTaskRunFeed('u1'),
    ]);
  });

  test.each(ACTIONS)('scheduled_task_run/%s refetches tasks, runs, the feed and the chat list', (action) => {
    expect(invalidationsFor(frame('scheduled_task_run', action, { id: 'r1' }), ctx)).toEqual([
      qk.scheduledTasks('u1'),
      qk.scheduledTaskRuns('u1'),
      qk.scheduledTaskRunFeed('u1'),
      qk.chats.all('u1'),
    ]);
  });

  test('scheduled events need a user and never throw without one', () => {
    expect(invalidationsFor(frame('scheduled_task', 'updated'))).toEqual([]);
    expect(invalidationsFor(frame('scheduled_task_run', 'updated'))).toEqual([]);
  });

  test('applyResourceEvent invalidates a task run list through the prefix', () => {
    const client = new QueryClient();
    client.setQueryData(qk.scheduledTaskRuns('u1', 't1'), { runs: [] });
    applyResourceEvent(client, frame('scheduled_task_run', 'updated', { id: 'r1' }), ctx);
    expect(client.getQueryState(qk.scheduledTaskRuns('u1', 't1')).isInvalidated).toBe(true);
  });

  test('every documented resource is handled without throwing', () => {
    RESOURCES.forEach((resource) => {
      ACTIONS.forEach((action) => {
        expect(() => invalidationsFor(frame(resource, action), ctx)).not.toThrow();
      });
    });
  });

  test('unknown resource or action is ignored', () => {
    expect(invalidationsFor(frame('widget', 'created'), ctx)).toEqual([]);
    expect(invalidationsFor(frame('chat', 'exploded'), ctx)).toEqual([]);
  });

  test('malformed input never throws and invalidates nothing', () => {
    [undefined, null, 42, 'x', {}, { type: 'resource_event' }, { type: 'resource_event', data: null },
      { type: 'resource_event', data: { resource: 5, action: 'created' } }].forEach((bad) => {
      expect(invalidationsFor(bad, ctx)).toEqual([]);
      expect(invalidationsFor(bad)).toEqual([]);
    });
  });

  test('user-scoped keys need a user id; admin keys do not', () => {
    expect(invalidationsFor(frame('chat', 'updated'), {})).toEqual([]);
    expect(invalidationsFor(frame('mcp_server', 'updated', { scope: 'user' }), { userId: null })).toEqual([]);
    expect(invalidationsFor(frame('env', 'updated', { scope: 'admin' }), {})).toEqual([qk.admin.env()]);
  });

  test('accepts a bare payload as well as a frame', () => {
    expect(invalidationsFor({ resource: 'chat', action: 'created', id: 'c1', scope: 'user' }, ctx)).toEqual([
      qk.chats.all('u1'),
    ]);
  });
});

describe('applyResourceEvent', () => {
  const makeClient = () => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });

  test('invalidates the mapped keys and returns them', () => {
    const client = makeClient();
    const spy = jest.spyOn(client, 'invalidateQueries');
    const keys = applyResourceEvent(client, frame('mcp_server', 'updated', { scope: 'admin' }), ctx);
    expect(keys).toEqual([qk.admin.mcpServers(), qk.admin.toolCache()]);
    expect(spy).toHaveBeenCalledWith({ queryKey: qk.admin.mcpServers() });
    expect(spy).toHaveBeenCalledWith({ queryKey: qk.admin.toolCache() });
  });

  test('chat/deleted also drops the chat entries and its row', () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), [{ chat_id: 'c1' }, { chat_id: 'c2' }]);
    client.setQueryData(qk.chats.archived('u1'), [{ chat_id: 'c1' }, { chat_id: 'c3' }]);
    client.setQueryData(qk.chat('u1', 'c1'), { x: 1 });
    client.setQueryData(qk.chat('u1', 'c2'), { x: 2 });
    applyResourceEvent(client, frame('chat', 'deleted', { id: 'c1' }), ctx);
    expect(client.getQueryData(qk.chat('u1', 'c1'))).toBeUndefined();
    expect(client.getQueryData(qk.chat('u1', 'c2'))).toEqual({ x: 2 });
    expect(client.getQueryData(qk.chats.active('u1')).map((c) => c.chat_id)).toEqual(['c2']);
    expect(client.getQueryData(qk.chats.archived('u1')).map((c) => c.chat_id)).toEqual(['c3']);
  });

  test('chat/archived does not remove the entries', () => {
    const client = makeClient();
    client.setQueryData(qk.chat('u1', 'c1'), { x: 1 });
    applyResourceEvent(client, frame('chat', 'archived', { id: 'c1' }), ctx);
    expect(client.getQueryData(qk.chat('u1', 'c1'))).toEqual({ x: 1 });
  });

  test('never throws, even when the client misbehaves', () => {
    const broken = { invalidateQueries: () => { throw new Error('boom'); }, removeQueries: jest.fn(), setQueryData: jest.fn() };
    expect(() => applyResourceEvent(broken, frame('chat', 'updated'), ctx)).not.toThrow();
    expect(() => applyResourceEvent(makeClient(), null, ctx)).not.toThrow();
  });
});

describe('cancelBrainInvalidation', () => {
  test('a pending debounced brain refetch never fires after the cache is cleared', () => {
    jest.useFakeTimers();
    try {
      const client = new QueryClient();
      const spy = jest.spyOn(client, 'invalidateQueries');
      applyResourceEvent(client, frame('knowledge', 'updated'), ctx);
      cancelBrainInvalidation(client);
      jest.advanceTimersByTime(BRAIN_REFETCH_DEBOUNCE_MS * 2);
      expect(spy).not.toHaveBeenCalled();
    } finally {
      jest.useRealTimers();
    }
  });
});
