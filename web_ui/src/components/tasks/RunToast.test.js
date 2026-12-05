import React from 'react';
import { render, screen, waitFor, fireEvent, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import { qk } from '../../query/keys';
import RunToast from './RunToast';

jest.mock('../../services/api');
jest.mock('../../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 'token' }),
}));

const run = (id, status, extra = {}) => ({
  id,
  task_id: 't1',
  task_name: 'Morning briefing',
  status,
  chat_id: `chat-${id}`,
  finished_at: '2026-01-01T10:00:00Z',
  ...extra,
});

const setup = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onOpenChat = jest.fn();
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <RunToast onOpenChat={onOpenChat} />
      </QueryClientProvider>
    </ThemeProvider>
  );
  return { client, onOpenChat };
};

beforeEach(() => {
  jest.resetAllMocks();
});

test('history is not announced; a newly finished run is announced once, however often the feed refetches', async () => {
  api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [run('old', 'succeeded')] });
  const { client, onOpenChat } = setup();
  await waitFor(() => expect(api.fetchScheduledTaskRunFeed).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(client.getQueryState(qk.scheduledTaskRunFeed('u1')).status).toBe('success'));
  expect(screen.queryByRole('alert')).toBeNull();

  api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [run('new', 'failed'), run('old', 'succeeded')] });
  await act(async () => { await client.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed('u1') }); });
  await screen.findByText('Morning briefing failed');

  // more refetches with the same runs: still a single toast
  await act(async () => { await client.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed('u1') }); });
  await act(async () => { await client.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed('u1') }); });
  expect(screen.getAllByText('Morning briefing failed')).toHaveLength(1);

  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(onOpenChat).toHaveBeenCalledWith('chat-new');
});

test('a run that was running and then succeeds says finished', async () => {
  api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [run('r', 'running', { finished_at: null })] });
  const { client } = setup();
  await waitFor(() => expect(api.fetchScheduledTaskRunFeed).toHaveBeenCalled());
  await waitFor(() => expect(client.getQueryState(qk.scheduledTaskRunFeed('u1')).status).toBe('success'));
  expect(screen.queryByRole('alert')).toBeNull();
  api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [run('r', 'succeeded')] });
  await act(async () => { await client.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed('u1') }); });
  await screen.findByText('Morning briefing finished');
});
