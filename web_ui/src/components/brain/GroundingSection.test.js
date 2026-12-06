import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import GroundingSection, { percent, toolSplitText } from './GroundingSection';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const DATA = {
  days: 7,
  turns: 20,
  turns_with_identifiers: 8,
  identifiers: 25,
  classes: { tool: 15, user: 2, earlier: 3, prompt: 0, none: 5 },
  none_rate: 0.2,
  tool_split: { read: 3, search: 9, other: 3, not_recorded: 0 },
  delegate_turns: 4,
  excluding_delegate_chats: {
    turns: 16,
    identifiers: 18,
    none_rate: 0.1,
    tool_split: { read: 3, search: 4, other: 1, not_recorded: 2 },
  },
  without_tool_calls: { turns: 6, identifiers: 5, none: 3, none_rate: 0.6 },
  with_tool_calls: { turns: 14, identifiers: 20, none: 2, none_rate: 0.1 },
  recent_none: [{ text: 'abc1234', kind: 'hex', date: '2026-12-05', chat: 'chat 1' }],
};

const renderSection = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <GroundingSection />
    </QueryClientProvider>
  );
};

beforeEach(() => jest.resetAllMocks());

describe('GroundingSection', () => {
  it('fetches nothing until it is opened', () => {
    renderSection();
    expect(api.fetchGrounding).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Grounding' })).toBeInTheDocument();
  });

  it('shows the rates, the split and the recent ungrounded identifiers', async () => {
    api.fetchGrounding.mockResolvedValue(DATA);
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Grounding' }));
    expect(await screen.findByText(/20 turns recorded, 8 with at least one identifier/)).toBeInTheDocument();
    expect(screen.getByText(/written by the runtime from string matching/i)).toBeInTheDocument();
    expect(screen.getByText('Identifiers cited: 25. Found nowhere: 20%.')).toBeInTheDocument();
    expect(screen.getByText(/Turns without tool calls: 6 turns, 5 identifiers, 3 found nowhere \(60%\)/)).toBeInTheDocument();
    expect(screen.getByText(/Turns with tool calls: 14 turns, 20 identifiers, 2 found nowhere \(10%\)/)).toBeInTheDocument();
    expect(screen.getByText('2026-12-05, chat 1: abc1234')).toBeInTheDocument();
    expect(api.fetchGrounding).toHaveBeenCalledWith(7);
  });

  it('splits the tool-found identifiers into read, search only and other, for all chats and without delegate chats', async () => {
    api.fetchGrounding.mockResolvedValue(DATA);
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Grounding' }));
    expect(
      await screen.findByText('Found in tools: read 3 (20%), search only 9 (60%), other tool 3 (20%)')
    ).toBeInTheDocument();
    expect(screen.getByText(/"Search only" means the identifier appeared in search or listing output but the content was not read in that turn\./)).toBeInTheDocument();
    expect(screen.getByText('Excluding delegate chats (4 turns left out)')).toBeInTheDocument();
    expect(screen.getByText('16 turns recorded, 18 identifiers cited. Found nowhere: 10%.')).toBeInTheDocument();
    expect(
      screen.getByText(/Found in tools: read 3 \(38%\), search only 4 \(50%\), other tool 1 \(13%\); 2 not recorded before this version/)
    ).toBeInTheDocument();
  });

  it('copes with an older server and with rows from before the split', async () => {
    const { tool_split, excluding_delegate_chats, delegate_turns, ...old } = DATA; // eslint-disable-line no-unused-vars
    api.fetchGrounding.mockResolvedValue(old);
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Grounding' }));
    expect(await screen.findByText(/20 turns recorded/)).toBeInTheDocument();
    expect(screen.queryByText(/Found in tools/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Excluding delegate chats/)).not.toBeInTheDocument();
    expect(toolSplitText({ read: 0, search: 0, other: 0, not_recorded: 5 })).toBe('not recorded before this version (5 identifiers)');
    expect(toolSplitText({ read: 0, search: 0, other: 0, not_recorded: 0 })).toBeNull();
  });

  it('says so when no turn has been recorded', async () => {
    api.fetchGrounding.mockResolvedValue({ ...DATA, turns: 0, identifiers: 0, none_rate: null, recent_none: [] });
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Grounding' }));
    expect(await screen.findByText('No turns have been recorded yet.')).toBeInTheDocument();
  });

  it('shows an error with a retry', async () => {
    api.fetchGrounding.mockRejectedValue(new Error('boom'));
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Grounding' }));
    expect(await screen.findByText('boom')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('formats a missing rate as n/a', () => {
    expect(percent(null)).toBe('n/a');
    expect(percent(0.256)).toBe('26%');
  });
});
