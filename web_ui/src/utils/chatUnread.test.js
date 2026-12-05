import {
  badgeText,
  isAttentive,
  isChatUnread,
  newMessageChats,
  newMessageToastText,
  shouldMarkRead,
  titleWithUnread,
  unreadChatCount,
} from './chatUnread';

const chat = (id, unread = 0, extra = {}) => ({ chat_id: id, chat_name: id, unread_count: unread, unread: unread > 0, ...extra });

test('badge text caps at 9+ and hides for a single message', () => {
  expect(badgeText(0)).toBe('');
  expect(badgeText(1)).toBe('');
  expect(badgeText(2)).toBe('2');
  expect(badgeText(9)).toBe('9');
  expect(badgeText(10)).toBe('9+');
});

test('legacy rows without unread fields are read; the open chat is never unread', () => {
  expect(isChatUnread({ chat_id: 'a', chat_name: 'a' })).toBe(false);
  expect(isChatUnread(chat('a', 2))).toBe(true);
  expect(isChatUnread(chat('a', 2), 'a')).toBe(false);
  expect(isChatUnread(chat('a', 2, { optimistic: true }))).toBe(false);
  expect(unreadChatCount([chat('a', 1), chat('b'), chat('c', 3)], 'c')).toBe(1);
});

test('title gets the unread chat count', () => {
  expect(titleWithUnread('Sparky', 0)).toBe('Sparky');
  expect(titleWithUnread('Sparky', 3)).toBe('(3) Sparky');
  expect(titleWithUnread('Sparky', 12)).toBe('(9+) Sparky');
});

test('visibility rule: visible and focused only', () => {
  expect(isAttentive({ visibilityState: 'visible', hasFocus: () => true })).toBe(true);
  expect(isAttentive({ visibilityState: 'hidden', hasFocus: () => true })).toBe(false);
  expect(isAttentive({ visibilityState: 'visible', hasFocus: () => false })).toBe(false);
  expect(isAttentive({ visibilityState: 'visible' })).toBe(true);
});

test('mark read only for the open, unread chat while attentive and nothing in flight', () => {
  const base = { chat: chat('a', 1), openChatId: 'a', attentive: true };
  expect(shouldMarkRead(base)).toBe(true);
  expect(shouldMarkRead({ ...base, attentive: false })).toBe(false);
  expect(shouldMarkRead({ ...base, inFlight: true })).toBe(false);
  expect(shouldMarkRead({ ...base, openChatId: 'b' })).toBe(false);
  expect(shouldMarkRead({ ...base, chat: chat('a', 0) })).toBe(false);
  expect(shouldMarkRead({ ...base, chat: null })).toBe(false);
});

describe('newMessageChats', () => {
  test('nothing on the first fetch', () => {
    expect(newMessageChats(null, [chat('a', 2)])).toEqual([]);
  });
  test('a chat whose unread count rose', () => {
    expect(newMessageChats([chat('a', 0), chat('b', 1)], [chat('a', 1), chat('b', 1)]).map((c) => c.chat_id)).toEqual(['a']);
  });
  test('an unchanged refetch (same message) does not toast again', () => {
    expect(newMessageChats([chat('a', 1)], [chat('a', 1)])).toEqual([]);
  });
  test('reading a chat (count drops) never toasts', () => {
    expect(newMessageChats([chat('a', 3)], [chat('a', 0)])).toEqual([]);
  });
  test('not for the open chat while attentive; nothing at all while hidden', () => {
    const prev = [chat('a', 0)];
    const next = [chat('a', 1)];
    expect(newMessageChats(prev, next, { openChatId: 'a' })).toEqual([]);
    expect(newMessageChats(prev, next, { openChatId: 'b' })).toHaveLength(1);
    expect(newMessageChats(prev, next, { attentive: false })).toEqual([]);
  });
  test('ignored ids (the user marked the chat unread) never toast', () => {
    expect(newMessageChats([chat('a')], [chat('a', 1)], { ignore: new Set(['a']) })).toEqual([]);
  });
  test('rows not seen before (new chat on resync) and optimistic or archived rows are ignored', () => {
    expect(newMessageChats([chat('a')], [chat('a'), chat('n', 1)])).toEqual([]);
    expect(newMessageChats([chat('a')], [chat('a', 1, { optimistic: true })])).toEqual([]);
    expect(newMessageChats([chat('a')], [chat('a', 1, { archived: true })])).toEqual([]);
  });
  test('several chats at once are all returned (one collapsed toast)', () => {
    const got = newMessageChats([chat('a'), chat('b'), chat('c')], [chat('a', 1), chat('b', 2), chat('c', 1)]);
    expect(got).toHaveLength(3);
    expect(newMessageToastText(got)).toBe('New messages in 3 chats');
  });
});

test('toast text names a single chat', () => {
  expect(newMessageToastText([chat('Trip plan')])).toBe('New message in Trip plan');
  expect(newMessageToastText([chat('x')], () => 'Custom')).toBe('New message in Custom');
  expect(newMessageToastText([])).toBe('');
});
