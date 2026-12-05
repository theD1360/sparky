import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import ChatUnreadManager, { clearHolds, holdUnread } from './ChatUnreadManager';
import { MARK_READ_DEBOUNCE_MS } from '../../utils/chatUnread';

let mockChats = [];
let mockUpdatedAt = 1;
const mockMutate = jest.fn();

jest.mock('../../query/hooks/useChats', () => ({
  useChats: () => ({ active: mockChats, isSuccess: true, dataUpdatedAt: mockUpdatedAt }),
}));
jest.mock('../../query/hooks/useChatMutations', () => ({
  useMarkChatRead: () => ({ mutate: mockMutate, isPending: false }),
}));

const chat = (id, unread = 0) => ({ chat_id: id, chat_name: id, unread_count: unread, unread: unread > 0 });

const setVisibility = (state, focused = true) => {
  Object.defineProperty(document, 'visibilityState', { value: state, configurable: true });
  document.hasFocus = () => focused;
};

const tree = (props) => <ChatUnreadManager openChatId={null} onOpenChat={() => {}} getChatTitle={(c) => c.chat_name} {...props} />;

function update(view, chats, props = {}) {
  mockChats = chats;
  mockUpdatedAt += 1;
  view.rerender(tree(props));
}

beforeEach(() => {
  clearHolds();
  jest.useFakeTimers();
  mockMutate.mockClear();
  mockChats = [chat('a'), chat('b')];
  mockUpdatedAt = 1;
  setVisibility('visible');
});

afterEach(() => {
  jest.useRealTimers();
});

test('marks the open chat read once, after a quiet period, however many refetches arrive', () => {
  mockChats = [chat('a', 1)];
  const view = render(tree({ openChatId: 'a' }));
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS - 100));
  update(view, [chat('a', 2)], { openChatId: 'a' });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS - 100));
  update(view, [chat('a', 3)], { openChatId: 'a' });
  expect(mockMutate).not.toHaveBeenCalled();
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS + 10));
  expect(mockMutate).toHaveBeenCalledTimes(1);
  expect(mockMutate).toHaveBeenCalledWith({ chatId: 'a' });
});

test('does not mark read while the tab is hidden, and does once it becomes visible again', () => {
  setVisibility('hidden');
  mockChats = [chat('a', 1)];
  render(tree({ openChatId: 'a' }));
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS * 3));
  expect(mockMutate).not.toHaveBeenCalled();
  setVisibility('visible');
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS + 10));
  expect(mockMutate).toHaveBeenCalledTimes(1);
});

test('does nothing for a read chat or when no chat is open', () => {
  mockChats = [chat('a', 0), chat('b', 2)];
  render(tree({ openChatId: 'a' }));
  render(tree({ openChatId: null }));
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS * 2));
  expect(mockMutate).not.toHaveBeenCalled();
});

test('toasts a new message in another chat, and Open chat opens it', () => {
  const onOpenChat = jest.fn();
  const view = render(tree({ openChatId: 'a', onOpenChat }));
  expect(screen.queryByRole('status')).toBeNull(); // first load only records
  update(view, [chat('a'), chat('b', 1)], { openChatId: 'a', onOpenChat });
  expect(screen.getByRole('status')).toHaveTextContent('New message in b');
  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(onOpenChat).toHaveBeenCalledWith('b');
});

test('no toast for the open chat while the tab is visible, nor on an unchanged refetch', () => {
  const view = render(tree({ openChatId: 'a' }));
  update(view, [chat('a', 1), chat('b')], { openChatId: 'a' });
  expect(screen.queryByRole('status')).toBeNull();
  update(view, [chat('a', 1), chat('b', 1)], { openChatId: 'a' });
  expect(screen.getByRole('status')).toHaveTextContent('New message in b');
  update(view, [chat('a', 1), chat('b', 1)], { openChatId: 'a' });
  expect(screen.getAllByRole('status')).toHaveLength(1);
});

test('several chats arriving together collapse into one toast', () => {
  const view = render(tree());
  update(view, [chat('a', 1), chat('b', 2)]);
  expect(screen.getAllByRole('status')).toHaveLength(1);
  expect(screen.getByRole('status')).toHaveTextContent('New messages in 2 chats');
  expect(screen.queryByRole('button', { name: 'Open chat' })).toBeNull();
});

test('the toast closes itself after about six seconds', () => {
  const view = render(tree());
  update(view, [chat('a', 1), chat('b')]);
  expect(screen.getByRole('status')).toBeInTheDocument();
  act(() => jest.advanceTimersByTime(6500));
  act(() => jest.advanceTimersByTime(1000));
  expect(screen.queryByRole('status')).toBeNull();
});

test('the tab title carries the unread chat count', () => {
  document.title = 'Sparky';
  const view = render(tree());
  expect(document.title).toBe('Sparky');
  update(view, [chat('a', 1), chat('b', 1)]);
  expect(document.title).toBe('(2) Sparky');
  update(view, [chat('a'), chat('b')]);
  expect(document.title).toBe('Sparky');
});

test('"Mark as unread" on the open chat is not undone until the user leaves and returns, or a new message arrives', () => {
  mockChats = [chat('a', 0), chat('b')];
  const view = render(tree({ openChatId: 'a' }));
  holdUnread('a');
  update(view, [chat('a', 1), chat('b')], { openChatId: 'a' });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS * 3));
  expect(mockMutate).not.toHaveBeenCalled();

  // leave and come back: marked read as usual
  update(view, [chat('a', 1), chat('b')], { openChatId: 'b' });
  update(view, [chat('a', 1), chat('b')], { openChatId: 'a' });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS + 10));
  expect(mockMutate).toHaveBeenCalledWith({ chatId: 'a' });
});

test('a new message after "Mark as unread" ends the hold', () => {
  mockChats = [chat('a', 0)];
  const view = render(tree({ openChatId: 'a' }));
  holdUnread('a');
  update(view, [chat('a', 1)], { openChatId: 'a' });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS * 2));
  expect(mockMutate).not.toHaveBeenCalled();
  update(view, [chat('a', 2)], { openChatId: 'a' });
  act(() => jest.advanceTimersByTime(MARK_READ_DEBOUNCE_MS + 10));
  expect(mockMutate).toHaveBeenCalledTimes(1);
});
