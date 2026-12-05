import React from 'react';
import { render, screen } from '@testing-library/react';
import ChatMessage, { viaLabel } from './ChatMessage';
import { buildMessagesFromHistory, cancelledStatusText, isDuplicateReply, isIdleStatus, isRunningStatus, userMessageFromFrame } from './chatHistory';
jest.mock('./Markdown', () => ({ __esModule: true, default: ({ children }) => children }));

describe('via label', () => {
  test('viaLabel only for mcp sources', () => {
    expect(viaLabel({ kind: 'mcp', client: 'Claude' })).toBe('via Claude');
    expect(viaLabel({ kind: 'mcp' })).toBe('via an external app');
    expect(viaLabel({ kind: 'web', client: 'x' })).toBeNull();
    expect(viaLabel(undefined)).toBeNull();
  });

  test('a user message from an MCP client shows "via <client>"', () => {
    render(<ChatMessage role="user" text="hello" source={{ kind: 'mcp', client: 'Claude' }} />);
    expect(screen.getByText('hello')).toBeInTheDocument();
    expect(screen.getByText('via Claude')).toBeInTheDocument();
  });

  test('a normal user message has no label', () => {
    render(<ChatMessage role="user" text="hello" />);
    expect(screen.queryByText(/^via /)).not.toBeInTheDocument();
  });
});

describe('source plumbing', () => {
  test('history keeps the source of a user message', () => {
    const out = buildMessagesFromHistory([
      { role: 'user', text: 'hi', source: { kind: 'mcp', client: 'Claude' } },
      { role: 'model', text: 'yo' },
    ]);
    expect(out[0].source).toEqual({ kind: 'mcp', client: 'Claude' });
    expect(out[1].source).toBeUndefined();
  });

  test('user_message frame becomes a transcript entry only for the open chat', () => {
    const frame = { type: 'user_message', chat_id: 'c1', data: { text: 'hey', source: { kind: 'mcp', client: 'Claude' } } };
    expect(userMessageFromFrame(frame, 'c1')).toEqual({ role: 'user', text: 'hey', source: { kind: 'mcp', client: 'Claude' } });
    expect(userMessageFromFrame(frame, 'c2')).toBeNull();
    expect(userMessageFromFrame(frame, null)).toBeNull();
    expect(userMessageFromFrame({ ...frame, chat_id: null }, null)).toBeNull();
    expect(userMessageFromFrame({ ...frame, data: {} }, 'c1')).toBeNull();
  });

  test('a running status frame is recognised; other status frames are not', () => {
    expect(isRunningStatus({ type: 'status', chat_id: 'c1', data: { message: 'Working on it.', state: 'running' } })).toBe(true);
    expect(isRunningStatus({ type: 'status', data: { message: 'The run was cancelled.', state: 'cancelled' } })).toBe(false);
    expect(isRunningStatus({ type: 'status', data: { message: 'Tools loaded' } })).toBe(false);
    expect(isRunningStatus(null)).toBe(false);
  });

  test('a reply already in the loaded history is not added a second time', () => {
    const history = buildMessagesFromHistory([
      { role: 'user', text: 'q' },
      { role: 'model', text: 'the answer' },
    ]);
    expect(isDuplicateReply(history, 'the answer')).toBe(true);
    expect(isDuplicateReply(history, 'another answer')).toBe(false);
    expect(isDuplicateReply([...history, { role: 'user', text: 'again' }], 'the answer')).toBe(false);
    expect(isDuplicateReply([{ role: 'bot', text: 'hi' }], 'hi')).toBe(true);
    expect(isDuplicateReply([], 'x')).toBe(false);
    expect(isDuplicateReply(history, '')).toBe(false);
  });

  test('an idle status frame is recognised and is not a running or cancelled one', () => {
    const idle = { type: 'status', chat_id: 'c1', data: { message: 'Nothing is running.', state: 'idle' } };
    expect(isIdleStatus(idle)).toBe(true);
    expect(isRunningStatus(idle)).toBe(false);
    expect(cancelledStatusText(idle)).toBeNull();
    expect(isIdleStatus({ data: { message: 'x' } })).toBe(false);
    expect(isIdleStatus(null)).toBe(false);
  });

  test('a cancelled status shows "Stopped" after a stop and the server reason otherwise', () => {
    const frame = (message) => ({ type: 'status', data: { message, state: 'cancelled' } });
    expect(cancelledStatusText(frame('The run was cancelled: you pressed stop.'))).toBe('Stopped');
    expect(cancelledStatusText(frame('The run was cancelled: it ran longer than the time limit.'))).toBe(
      'The run was cancelled: it ran longer than the time limit.'
    );
    expect(cancelledStatusText(frame(''))).toBe('Stopped');
    expect(cancelledStatusText({ data: { message: 'Tools loaded' } })).toBeNull();
  });
});
