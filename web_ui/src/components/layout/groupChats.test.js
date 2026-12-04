import { groupChatsByRecency } from './Sidebar';

const NOW = new Date(2026, 5, 15, 12, 0, 0); // Monday 15 June 2026, local time
const at = (daysAgo, hour = 9) => new Date(2026, 5, 15 - daysAgo, hour, 0, 0).toISOString();
const chat = (id, updated_at) => ({ chat_id: id, chat_name: id, updated_at });

describe('groupChatsByRecency', () => {
  test('buckets chats and omits empty groups', () => {
    const groups = groupChatsByRecency(
      [chat('old', at(30)), chat('today', at(0)), chat('yest', at(1)), chat('week', at(3))],
      NOW
    );
    expect(groups.map((g) => g.label)).toEqual(['Today', 'Yesterday', 'Earlier this week', 'Older']);
    expect(groups.map((g) => g.chats[0].chat_id)).toEqual(['today', 'yest', 'week', 'old']);
  });

  test('sorts newest first inside a group', () => {
    const [today] = groupChatsByRecency([chat('a', at(0, 8)), chat('b', at(0, 11))], NOW);
    expect(today.chats.map((c) => c.chat_id)).toEqual(['b', 'a']);
  });

  test('chats without a usable timestamp land in Older', () => {
    const groups = groupChatsByRecency([chat('x', undefined), chat('y', 'not a date')], NOW);
    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe('Older');
  });

  test('an optimistic chat stamped now sorts to the top of Today', () => {
    const [today] = groupChatsByRecency([chat('server', at(0, 8)), chat('fresh', NOW.toISOString())], NOW);
    expect(today.chats[0].chat_id).toBe('fresh');
  });

  test('returns nothing for no chats', () => {
    expect(groupChatsByRecency([], NOW)).toEqual([]);
  });
});
