import { groupMessages } from './groupMessages';

const user = (text) => ({ role: 'user', text });
const bot = (text) => ({ role: 'bot', text });
const tool = (name) => ({ role: 'tool', toolName: name });
const toolUse = (name) => ({ role: 'tool_use', toolData: { name } });

describe('groupMessages', () => {
  test('groups consecutive tool messages and leaves others alone', () => {
    const t1 = tool('a');
    const t2 = toolUse('b');
    const items = groupMessages([user('hi'), t1, t2, bot('done')]);
    expect(items.map((i) => i.type)).toEqual(['message', 'tools', 'message']);
    expect(items[1].messages).toEqual([t1, t2]);
    expect(items[1].key).toBe('tools-1');
  });

  test('a message between tools splits them into two groups', () => {
    const items = groupMessages([tool('a'), bot('x'), tool('b')]);
    expect(items.map((i) => i.type)).toEqual(['tools', 'message', 'tools']);
  });

  test('returns an empty list for no messages', () => {
    expect(groupMessages([])).toEqual([]);
  });

  test('keeps unchanged entries referentially stable across updates', () => {
    const u = user('q');
    const t1 = tool('a');
    const before = groupMessages([u, t1]);
    const after = groupMessages([u, t1, bot('answer')], before);
    expect(after[0]).toBe(before[0]);
    expect(after[1]).toBe(before[1]);
    expect(after).toHaveLength(3);
  });

  test('a group that gained a member is a new object, earlier groups stay stable', () => {
    const t1 = tool('a');
    const b = bot('x');
    const t2 = toolUse('b');
    const before = groupMessages([t1, b, t2]);
    const t2Done = tool('b');
    const after = groupMessages([t1, b, t2Done], before);
    expect(after[0]).toBe(before[0]);
    expect(after[1]).toBe(before[1]);
    expect(after[2]).not.toBe(before[2]);
  });
});
