import React from 'react';
import { renderHook, act, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import {
  useScheduledTasks,
  useToggleScheduledTask,
  useDeleteScheduledTask,
  useScheduledTaskRuns,
  useScheduledTaskRunFeed,
  FEED_POLL_MS,
  useSchedulePreview,
  patchTask,
} from './useScheduledTasks';
import { qk } from '../keys';

jest.mock('../../services/api');
jest.mock('../../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 'token' }),
}));

const makeClient = () =>
  new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } });
const wrapperFor = (client) =>
  function Wrapper({ children }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
const tasks = () => [
  { id: 'a', name: 'A', enabled: true, last_status: null },
  { id: 'b', name: 'B', enabled: true, last_status: 'succeeded' },
  { id: 'c', name: 'C', enabled: false, last_status: null },
];
const listOf = (client) => client.getQueryData(qk.scheduledTasks('u1')).tasks;

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchScheduledTasks.mockResolvedValue({ tasks: tasks() });
});

describe('scheduled task hooks', () => {
  test('useScheduledTasks exposes the list', async () => {
    const { result } = renderHook(() => useScheduledTasks(), { wrapper: wrapperFor(makeClient()) });
    await waitFor(() => expect(result.current.tasks).toHaveLength(3));
  });

  test('patchTask changes one row only', () => {
    const next = patchTask({ tasks: tasks() }, 'b', { enabled: false });
    expect(next.tasks.map((t) => t.enabled)).toEqual([true, false, false]);
    expect(patchTask(undefined, 'b', {})).toBeUndefined();
  });

  test('toggle flips the switch at once, calls pause, then refetches', async () => {
    const client = makeClient();
    client.setQueryData(qk.scheduledTasks('u1'), { tasks: tasks() });
    let release;
    api.setScheduledTaskEnabled.mockReturnValue(new Promise((r) => { release = r; }));
    const { result } = renderHook(() => useToggleScheduledTask(), { wrapper: wrapperFor(client) });
    act(() => { result.current.mutate({ id: 'a', enabled: false }); });
    await waitFor(() => expect(listOf(client)[0].enabled).toBe(false));
    expect(api.setScheduledTaskEnabled).toHaveBeenCalledWith('a', false);
    await act(async () => { release({}); });
    await waitFor(() => expect(client.getQueryState(qk.scheduledTasks('u1')).isInvalidated).toBe(true));
  });

  test('a failed toggle puts back only that row, leaving another edit alone', async () => {
    const client = makeClient();
    client.setQueryData(qk.scheduledTasks('u1'), { tasks: tasks() });
    api.setScheduledTaskEnabled.mockRejectedValue(new Error('nope'));
    api.fetchScheduledTasks.mockReturnValue(new Promise(() => {})); // keep the settle refetch from overwriting
    const { result } = renderHook(() => useToggleScheduledTask(), { wrapper: wrapperFor(client) });
    client.setQueryData(qk.scheduledTasks('u1'), (d) => patchTask(d, 'c', { enabled: true })); // another edit
    await act(async () => {
      await result.current.mutateAsync({ id: 'a', enabled: false }).catch(() => {});
    });
    expect(listOf(client).map((t) => t.enabled)).toEqual([true, true, true]);
  });

  test('delete removes the row at once and a failure reinserts it in place', async () => {
    const client = makeClient();
    client.setQueryData(qk.scheduledTasks('u1'), { tasks: tasks() });
    api.deleteScheduledTask.mockRejectedValue(new Error('nope'));
    api.fetchScheduledTasks.mockReturnValue(new Promise(() => {}));
    api.fetchScheduledTaskRunFeed.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useDeleteScheduledTask(), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ id: 'b' }).catch(() => {});
    });
    expect(listOf(client).map((t) => t.id)).toEqual(['a', 'b', 'c']);
  });

  test('delete succeeds: the row is gone', async () => {
    const client = makeClient();
    client.setQueryData(qk.scheduledTasks('u1'), { tasks: tasks() });
    api.deleteScheduledTask.mockResolvedValue(null);
    api.fetchScheduledTasks.mockReturnValue(new Promise(() => {}));
    api.fetchScheduledTaskRunFeed.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useDeleteScheduledTask(), { wrapper: wrapperFor(client) });
    await act(async () => { await result.current.mutateAsync({ id: 'b' }); });
    expect(listOf(client).map((t) => t.id)).toEqual(['a', 'c']);
  });

  test('runs load only for a task id', async () => {
    api.fetchScheduledTaskRuns.mockResolvedValue({ runs: [{ id: 'r1', status: 'failed' }] });
    const view = renderHook(() => useScheduledTaskRuns(null), { wrapper: wrapperFor(makeClient()) });
    expect(view.result.current.fetchStatus).toBe('idle');
    const { result } = renderHook(() => useScheduledTaskRuns('a'), { wrapper: wrapperFor(makeClient()) });
    await waitFor(() => expect(result.current.runs).toHaveLength(1));
    expect(api.fetchScheduledTaskRuns).toHaveBeenCalledWith('a');
  });

  test('preview is debounced and a 400 detail is exposed', async () => {
    const err = Object.assign(new Error('x'), { status: 400, detail: 'Cron runs too often' });
    api.previewSchedule.mockRejectedValue(err);
    const schedule = { kind: 'cron', cron: '* * * * *', timezone: 'UTC' };
    const { result } = renderHook(() => useSchedulePreview(schedule, { delay: 10 }), { wrapper: wrapperFor(makeClient()) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error.detail).toBe('Cron runs too often');
    expect(api.previewSchedule).toHaveBeenCalledTimes(1);
  });

  test('the run feed polls slowly and refetches on focus even with nothing active', async () => {
    api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [{ id: 'r1', status: 'succeeded' }] });
    const client = makeClient();
    const { result } = renderHook(() => useScheduledTaskRunFeed(), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.runs).toHaveLength(1));
    const query = client.getQueryCache().find({ queryKey: qk.scheduledTaskRunFeed('u1') });
    expect(query.options.refetchOnWindowFocus).toBe(true);
    expect(query.options.refetchInterval({ state: { data: { runs: [] } } })).toBe(FEED_POLL_MS);
    expect(FEED_POLL_MS).toBe(60000);
    expect(query.options.refetchInterval({ state: { data: { runs: [{ status: 'running' }] } } })).toBeLessThan(FEED_POLL_MS);
  });
});
