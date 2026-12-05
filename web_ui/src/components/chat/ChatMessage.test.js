import React from 'react';
import { render, screen } from '@testing-library/react';
import ChatMessage, { viaLabel } from './ChatMessage';
import { buildMessagesFromHistory, userMessageFromFrame } from './chatHistory';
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
});
