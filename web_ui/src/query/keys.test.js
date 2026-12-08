import { brainGraphParams } from '../utils/brain';
import { qk, chatEntriesKey } from './keys';

describe('query key factory', () => {
  test('keys are stable: equal input gives equal keys', () => {
    expect(qk.chats.all('u1')).toEqual(['chats', 'u1']);
    expect(qk.chats.active('u1')).toEqual(['chats', 'u1', 'active']);
    expect(qk.chats.archived('u1')).toEqual(['chats', 'u1', 'archived']);
    expect(qk.chats.active('u1')).toEqual(qk.chats.active('u1'));
    expect(qk.chat('u1', 'c1')).toEqual(['chat', 'u1', 'c1']);
    expect(qk.models()).toEqual(['models']);
    expect(qk.me()).toEqual(['me']);
    expect(qk.userMcpServers('u1')).toEqual(['mcp-servers', 'u1']);
  });

  test('scheduled task keys', () => {
    expect(qk.scheduledTasks('u1')).toEqual(['scheduled-tasks', 'u1']);
    expect(qk.scheduledTaskRuns('u1', 't1')).toEqual(['scheduled-task-runs', 'u1', 't1']);
    expect(qk.scheduledTaskRunFeed('u1')).toEqual(['scheduled-task-feed', 'u1']);
    // no task id: the prefix of every task's run list
    expect(qk.scheduledTaskRuns('u1', 't1').slice(0, 2)).toEqual(qk.scheduledTaskRuns('u1'));
    expect(qk.scheduledTasks('u1')).not.toEqual(qk.scheduledTasks('u2'));
  });

  test('admin keys', () => {
    expect(qk.admin.mcpServers()).toEqual(['admin', 'mcp-servers']);
    expect(qk.admin.users()).toEqual(['admin', 'users']);
    expect(qk.admin.env()).toEqual(['admin', 'env']);
    expect(qk.admin.system()).toEqual(['admin', 'system']);
    expect(qk.admin.toolCache()).toEqual(['admin', 'tool-cache']);
    expect(qk.admin.skills()).toEqual(['admin', 'skills']);
    expect(qk.admin.skill('server', 'x')).toEqual(['admin', 'skills', 'item', 'server', 'x']);
  });

  test('user-scoped keys differ per user, so accounts never share cache entries', () => {
    expect(qk.chats.active('u1')).not.toEqual(qk.chats.active('u2'));
    expect(qk.userMcpServers('u1')).not.toEqual(qk.userMcpServers('u2'));
  });

  test('no two different resources share a key', () => {
    const all = [
      qk.chats.all('u'),
      qk.chats.active('u'),
      qk.chats.archived('u'),
      qk.chat('u', 'c'),
      qk.models(),
      qk.me(),
      qk.userMcpServers('u'),
      qk.skills('u'),
      qk.skill('u', 'user', 'n'),
      qk.admin.mcpServers(),
      qk.admin.users(),
      qk.admin.roles(),
      qk.admin.permissions(),
      qk.admin.env(),
      qk.admin.system(),
      qk.admin.toolCache(),
    ].map((k) => JSON.stringify(k));
    expect(new Set(all).size).toBe(all.length);
  });

  test('a skill key lives under the skills prefix of its user', () => {
    expect(qk.skill('u1', 'user', 'n').slice(0, 2)).toEqual(qk.skills('u1'));
    expect(qk.skills('u1')).not.toEqual(qk.skills('u2'));
  });

  test('both chat lists live under the shared chats prefix', () => {
    expect(qk.chats.active('u1').slice(0, 2)).toEqual(qk.chats.all('u1'));
    expect(qk.chats.archived('u1').slice(0, 2)).toEqual(qk.chats.all('u1'));
  });

  test('the per-chat prefix matches every chat key of that user', () => {
    expect(qk.chat('u1', 'c9').slice(0, 2)).toEqual(chatEntriesKey('u1'));
  });

  test('the episodes flag is part of the brain graph and node keys', () => {
    expect(qk.brainGraph('u', brainGraphParams(true))).not.toEqual(qk.brainGraph('u', brainGraphParams(false)));
    expect(qk.brainNode('u', 'n', true)).not.toEqual(qk.brainNode('u', 'n', false));
    expect(qk.brainNode('u', 'n')).toEqual(qk.brainNode('u', 'n', false));
    expect(qk.brainGraph('u', brainGraphParams(true)).slice(0, 2)).toEqual(qk.brain('u'));
  });
});
