import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import OutsideViewSection, { runErrorMessage } from './OutsideViewSection';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const RUN = {
  id: 'r1',
  created_at: new Date(Date.now() - 3 * 3600 * 1000).toISOString(),
  chat_count: 11,
  model: 'm',
  comparison_available: true,
  observations: [],
  matched: [{ observation: { statement: 'The assistant restates the question', kind: 'habit', chats: 3 }, view: { handle: 'abcd1234', text: 'I restate questions' } }],
  unseen_by_you: [{ statement: 'The assistant hedges numbers', kind: 'weakness', chats: 2 }],
  unobserved: [{ handle: 'beef0001', text: 'I value short answers' }],
};

const renderSection = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <OutsideViewSection />
    </QueryClientProvider>
  );
};

beforeEach(() => jest.resetAllMocks());

describe('OutsideViewSection', () => {
  it('fetches nothing until it is opened', () => {
    renderSection();
    expect(api.fetchOutsideView).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Outside view' })).toBeInTheDocument();
  });

  it('shows the date, the chat count and the three lists', async () => {
    api.fetchOutsideView.mockResolvedValue({ run: RUN, min_interval_hours: 6 });
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Outside view' }));
    expect(await screen.findByText(/from 11 recent chats/)).toBeInTheDocument();
    expect(screen.getByText(/not a measurement/)).toBeInTheDocument();
    expect(screen.getByText(/restates the question \(view abcd1234\)/)).toBeInTheDocument();
    expect(screen.getByText('The assistant hedges numbers')).toBeInTheDocument();
    expect(screen.getByText('beef0001: I value short answers')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Matched' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Unseen by Sparky' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Unobserved' })).toBeInTheDocument();
  });

  it('says so when no run exists yet', async () => {
    api.fetchOutsideView.mockResolvedValue({ run: null, min_interval_hours: 6 });
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Outside view' }));
    expect(await screen.findByText('No outside view has been run yet.')).toBeInTheDocument();
  });

  it('Run again queues a run and says it is queued', async () => {
    api.fetchOutsideView.mockResolvedValue({ run: null, min_interval_hours: 6 });
    api.queueOutsideView.mockResolvedValue({ queued: true, already: false });
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Outside view' }));
    await screen.findByText('No outside view has been run yet.');
    fireEvent.click(screen.getByRole('button', { name: 'Run again' }));
    expect(await screen.findByText(/Queued\./)).toBeInTheDocument();
    expect(api.queueOutsideView).toHaveBeenCalledTimes(1);
  });

  it('shows the rate limit in plain words', async () => {
    api.fetchOutsideView.mockResolvedValue({ run: RUN, min_interval_hours: 6 });
    api.queueOutsideView.mockRejectedValue(Object.assign(new Error('x'), { status: 429 }));
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Outside view' }));
    await screen.findByText(/from 11 recent chats/);
    fireEvent.click(screen.getByRole('button', { name: 'Run again' }));
    expect(await screen.findByText('The outside view ran recently. Try again later.')).toBeInTheDocument();
    expect(screen.queryByText(/Queued\./)).not.toBeInTheDocument();
  });

  it('lists only the observations when the comparison is not available', async () => {
    api.fetchOutsideView.mockResolvedValue({
      run: { ...RUN, comparison_available: false, observations: [{ statement: 'The assistant opens with a recap', kind: 'habit', chats: 2 }], matched: [], unseen_by_you: [], unobserved: [] },
      min_interval_hours: 6,
    });
    renderSection();
    fireEvent.click(screen.getByRole('button', { name: 'Outside view' }));
    expect(await screen.findByText('The assistant opens with a recap')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Matched' })).not.toBeInTheDocument();
  });

  it('words errors', () => {
    expect(runErrorMessage({ status: 429 })).toMatch(/ran recently/);
    expect(runErrorMessage({ status: 503, detail: 'Could not queue the outside view.' })).toBe('Could not queue the outside view.');
    expect(runErrorMessage(null)).toBe('Could not queue the outside view.');
  });
});
