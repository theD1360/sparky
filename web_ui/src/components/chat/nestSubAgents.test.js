import { nestSubAgents } from './nestSubAgents';
import { groupMessages } from './groupMessages';

const use = (name, callId, extra = {}) => ({ role: 'tool_use', toolName: name, toolData: { name, args: {} }, callId, ...extra });
const done = (name, callId, extra = {}) => ({ role: 'tool', toolName: name, args: {}, result: 'ok', status: 'success', callId, ...extra });
const child = (msg, parent, agent = 'researcher') => ({ ...msg, parentCallId: parent, agent });
const bot = (text) => ({ role: 'bot', text });

describe('nestSubAgents', () => {
  test('without a task call the transcript is returned as is', () => {
    const messages = [bot('hi'), done('read_file', 'c1')];
    expect(nestSubAgents(messages)).toBe(messages);
  });

  test('folds the entries of a sub-agent into its task call', () => {
    const task = use('task', 't1');
    const a = child(done('fetch', 'c1'), 't1');
    const thought = { role: 'thought', text: 'hm', parentCallId: 't1', agent: 'researcher' };
    const top = done('read_file', 'c9');
    const out = nestSubAgents([bot('go'), task, a, thought, top]);
    expect(out).toHaveLength(3);
    expect(out[1]).toEqual({ role: 'subagent', callId: 't1', task, children: [a, thought] });
    expect(out[2]).toBe(top);
  });

  test('parallel task calls each get their own card with their own steps', () => {
    const t1 = use('task', 't1');
    const t2 = use('task', 't2');
    const a1 = child(use('fetch', 'a1'), 't1');
    const b1 = child(use('fetch', 'b1'), 't2');
    const a2 = child(done('fetch', 'a2'), 't1');
    const out = nestSubAgents([t1, t2, a1, b1, a2]);
    expect(out.map((m) => m.callId)).toEqual(['t1', 't2']);
    expect(out[0].children).toEqual([a1, a2]);
    expect(out[1].children).toEqual([b1]);
  });

  test('a finished task call is the paired tool entry', () => {
    const task = done('task', 't1', { result: 'the report' });
    expect(nestSubAgents([task])[0].task).toBe(task);
  });

  test('entries whose parent is not in the transcript stay in place', () => {
    const orphan = child(done('fetch', 'c1'), 'missing');
    expect(nestSubAgents([use('task', 't1'), orphan])[1]).toBe(orphan);
  });

  test('a task call without an id is not a card', () => {
    const task = use('task', undefined);
    expect(nestSubAgents([task])).toEqual([task]);
  });

  test('a task call inside a sub-agent becomes a nested card', () => {
    const outer = use('task', 't1');
    const inner = child(use('task', 't2'), 't1');
    const leaf = child(done('fetch', 'c1'), 't2');
    const out = nestSubAgents([outer, inner, leaf]);
    expect(out).toHaveLength(1);
    expect(out[0].children[0]).toMatchObject({ role: 'subagent', callId: 't2', children: [leaf] });
  });

  test('keeps unchanged cards referentially stable; a card that gained a step is new', () => {
    const t1 = use('task', 't1');
    const t2 = use('task', 't2');
    const a1 = child(done('fetch', 'a1'), 't1');
    const b1 = child(use('fetch', 'b1'), 't2');
    const before = nestSubAgents([t1, t2, a1, b1]);
    const b1Done = child(done('fetch', 'b1'), 't2');
    const after = nestSubAgents([t1, t2, a1, b1Done], before);
    expect(after[0]).toBe(before[0]);
    expect(after[1]).not.toBe(before[1]);
    const again = nestSubAgents([t1, t2, a1, b1Done], after);
    expect(again[0]).toBe(after[0]);
    expect(again[1]).toBe(after[1]);
  });

  test('groupMessages gives a card its own item between tool groups', () => {
    const before = done('read_file', 'c1');
    const nested = nestSubAgents([before, use('task', 't1'), child(done('fetch', 'x'), 't1'), bot('end')]);
    const items = groupMessages(nested);
    expect(items.map((i) => i.type)).toEqual(['tools', 'subagent', 'message']);
    expect(items[1].key).toBe('subagent-t1');
    expect(groupMessages(nested, items)[1]).toBe(items[1]);
  });
});
