import {
  renameInList,
  removeFromList,
  patchRow,
  insertRow,
  findRow,
  setModelInList,
  setLearningInList,
  isLearningEnabled,
  chatSpeaker,
  speakerHelp,
  cleanSpeaker,
  isReservedSpeaker,
  addOptimisticRow,
  removeOptimisticRow,
  mergeServerChats,
  OPTIMISTIC_ROW_TTL_MS,
} from './chatCache';

const list = () => [
  { chat_id: 'a', chat_name: 'A', archived: false },
  { chat_id: 'b', chat_name: 'B', archived: true },
];

describe('chat list transforms', () => {
  test('rename, archive, model and remove touch only the target and never mutate the input', () => {
    const input = list();
    expect(renameInList(input, 'a', 'Z')[0].chat_name).toBe('Z');
    expect(renameInList(input, 'a', 'Z')[1]).toBe(input[1]);
    expect(patchRow(input, 'a', { archived: true })[0].archived).toBe(true);
    expect(setModelInList(input, 'b', 'm')[1].model).toBe('m');
    expect(removeFromList(input, 'a').map((c) => c.chat_id)).toEqual(['b']);
    expect(input).toEqual(list());
  });

  test('an unloaded cache (undefined) is treated as empty', () => {
    expect(renameInList(undefined, 'a', 'x')).toEqual([]);
    expect(removeFromList(undefined, 'a')).toEqual([]);
  });

  test('addOptimisticRow adds one provisional row once', () => {
    const once = addOptimisticRow(list(), 'n', '2026-01-01T00:00:00.000Z');
    expect(once[0]).toMatchObject({ chat_id: 'n', chat_name: 'New Chat', optimistic: true, archived: false });
    expect(addOptimisticRow(once, 'n')).toBe(once);
    expect(addOptimisticRow(undefined, 'n')).toHaveLength(1);
  });

  test('removeOptimisticRow leaves a real server row with the same id', () => {
    const withRow = addOptimisticRow(list(), 'n');
    expect(removeOptimisticRow(withRow, 'n').map((c) => c.chat_id)).toEqual(['a', 'b']);
    const real = [...list(), { chat_id: 'n', chat_name: 'Real' }];
    expect(removeOptimisticRow(real, 'n')).toHaveLength(3);
  });
});

describe('mergeServerChats', () => {
  const now = Date.parse('2026-01-01T00:01:00.000Z');
  const row = (at) => ({ chat_id: 'n', optimistic: true, updated_at: at });

  test('the server row replaces the provisional one', () => {
    const merged = mergeServerChats([{ chat_id: 'n', chat_name: 'Real' }], [row('2026-01-01T00:00:50.000Z')], now);
    expect(merged).toEqual([{ chat_id: 'n', chat_name: 'Real' }]);
  });

  test('a young provisional row the server does not list yet survives the refetch', () => {
    const merged = mergeServerChats([{ chat_id: 'a' }], [row('2026-01-01T00:00:50.000Z')], now);
    expect(merged.map((c) => c.chat_id)).toEqual(['n', 'a']);
  });

  test('an old provisional row is dropped', () => {
    const old = new Date(now - OPTIMISTIC_ROW_TTL_MS - 1000).toISOString();
    expect(mergeServerChats([{ chat_id: 'a' }], [row(old)], now).map((c) => c.chat_id)).toEqual(['a']);
  });

  test('server rows are authoritative: stale non-provisional cache rows are not kept', () => {
    expect(mergeServerChats([{ chat_id: 'a' }], [{ chat_id: 'gone' }], now).map((c) => c.chat_id)).toEqual(['a']);
    expect(mergeServerChats(undefined, undefined, now)).toEqual([]);
  });
});

describe('row helpers', () => {
  test('insertRow puts a row back at its position, clamped, and never duplicates', () => {
    const l = [{ chat_id: 'a' }, { chat_id: 'c' }];
    expect(insertRow(l, { chat_id: 'b' }, 1).map((c) => c.chat_id)).toEqual(['a', 'b', 'c']);
    expect(insertRow(l, { chat_id: 'z' }, 99).map((c) => c.chat_id)).toEqual(['a', 'c', 'z']);
    expect(insertRow(l, { chat_id: 'a' }, 0)).toBe(l);
    expect(insertRow(undefined, { chat_id: 'a' }, 3)).toEqual([{ chat_id: 'a' }]);
  });

  test('findRow gives the row and index, null when absent or the list is not loaded', () => {
    expect(findRow(list(), 'b')).toEqual({ row: list()[1], index: 1 });
    expect(findRow(list(), 'x')).toBeNull();
    expect(findRow(undefined, 'a')).toBeNull();
  });
});

describe('learning flag', () => {
  test('setLearningInList changes one row without mutating the list', () => {
    const before = list();
    const after = setLearningInList(before, 'a', false);
    expect(after[0].learning_enabled).toBe(false);
    expect(after.slice(1)).toEqual(before.slice(1));
    expect(before[0].learning_enabled).toBeUndefined();
  });

  test('learning is on unless the chat says false', () => {
    expect(isLearningEnabled({ learning_enabled: false })).toBe(false);
    expect(isLearningEnabled({ learning_enabled: true })).toBe(true);
    expect(isLearningEnabled({})).toBe(true);
    expect(isLearningEnabled(undefined)).toBe(true);
  });
});

describe('speaker', () => {
  test('chatSpeaker is the name, or empty when the owner is talking', () => {
    expect(chatSpeaker({ speaker: 'Claude' })).toBe('Claude');
    expect(chatSpeaker({ speaker: null })).toBe('');
    expect(chatSpeaker({})).toBe('');
    expect(chatSpeaker(undefined)).toBe('');
  });

  test('cleanSpeaker mirrors the server rules', () => {
    expect(cleanSpeaker('  Cla(ude): [bot]\n *x* ')).toBe('Claude bot x');
    expect(cleanSpeaker('a'.repeat(100))).toHaveLength(60);
    expect(cleanSpeaker(null)).toBe('');
  });

  test('reserved names are recognised case-insensitively', () => {
    expect(isReservedSpeaker('The Account Owner')).toBe(true);
    expect(isReservedSpeaker('(User)')).toBe(true);
    expect(isReservedSpeaker('Claude')).toBe(false);
  });

  test('the chip help names the speaker', () => {
    expect(speakerHelp('Claude')).toMatch(/^Claude is talking, not you/);
  });
});
