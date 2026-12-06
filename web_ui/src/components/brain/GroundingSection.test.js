import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import GroundingSection, { percent } from './GroundingSection';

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
