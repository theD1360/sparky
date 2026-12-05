import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchScheduledTasks,
  createScheduledTask,
  updateScheduledTask,
  deleteScheduledTask,
  runScheduledTaskNow,
  setScheduledTaskEnabled,
  fetchScheduledTaskRuns,
  fetchScheduledTaskRunFeed,
  previewSchedule,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';
import { hasActiveRun } from '../../utils/taskRuns';

const EMPTY = [];
/** While a run is queued or running the lists poll, in case a resource event is missed. */
export const ACTIVE_POLL_MS = 15000;
/** The run feed always polls slowly (and refetches on window focus), so toasts and the sidebar dot
 *  work on routes where the socket is not connected. */
export const FEED_POLL_MS = 60000;

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/** The user's scheduled tasks. */
export function useScheduledTasks({ enabled = true } = {}) {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.scheduledTasks(userId),
    enabled: enabledBase && enabled,
    queryFn: fetchScheduledTasks,
    refetchInterval: (q) => {
      const tasks = (q.state.data && q.state.data.tasks) || EMPTY;
      return tasks.some((t) => t.last_status === 'running' || t.last_status === 'queued') ? ACTIVE_POLL_MS : false;
    },
  });
  return { ...query, tasks: (query.data && query.data.tasks) || EMPTY };
}

/** Recent runs of all tasks (the notification and sidebar-dot source). */
export function useScheduledTaskRunFeed({ enabled = true } = {}) {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.scheduledTaskRunFeed(userId),
    enabled: enabledBase && enabled,
    queryFn: () => fetchScheduledTaskRunFeed(),
    refetchInterval: (q) => (hasActiveRun(q.state.data && q.state.data.runs) ? ACTIVE_POLL_MS : FEED_POLL_MS),
    refetchOnWindowFocus: true,
  });
  return { ...query, runs: (query.data && query.data.runs) || EMPTY };
}

/** Runs of one task, newest first. `taskId` null keeps it idle (drawer closed). */
export function useScheduledTaskRuns(taskId) {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.scheduledTaskRuns(userId, taskId),
    enabled: enabledBase && Boolean(taskId),
    queryFn: () => fetchScheduledTaskRuns(taskId),
    refetchInterval: (q) => (hasActiveRun(q.state.data && q.state.data.runs) ? ACTIVE_POLL_MS : false),
  });
  return { ...query, runs: (query.data && query.data.runs) || EMPTY };
}

/** mutateAsync(spec) resolves with the created task. */
export function useCreateScheduledTask() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (spec) => createScheduledTask(spec),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.scheduledTasks(userId) }),
  });
}

/** mutateAsync({ id, spec }). */
export function useUpdateScheduledTask() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, spec }) => updateScheduledTask(id, spec),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.scheduledTasks(userId) }),
  });
}

/** The list with one task's fields changed (pure; shared by the optimistic edits). */
export const patchTask = (data, id, fields) =>
  data ? { ...data, tasks: (data.tasks || []).map((t) => (t.id === id ? { ...t, ...fields } : t)) } : data;

/** The list without one task. */
export const withoutTask = (data, id) =>
  data ? { ...data, tasks: (data.tasks || []).filter((t) => t.id !== id) } : data;

/**
 * mutate({ id, enabled }): the switch flips at once; on failure only that row's `enabled` goes back.
 */
export function useToggleScheduledTask() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  const key = qk.scheduledTasks(userId);
  return useMutation({
    mutationFn: ({ id, enabled }) => setScheduledTaskEnabled(id, enabled),
    onMutate: async ({ id, enabled }) => {
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData(key, (data) => patchTask(data, id, { enabled }));
    },
    onError: (error, { id, enabled }) => {
      queryClient.setQueryData(key, (data) => patchTask(data, id, { enabled: !enabled }));
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/** mutateAsync({ id }): the row disappears at once; a failed delete puts it back at its old position. */
export function useDeleteScheduledTask() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  const key = qk.scheduledTasks(userId);
  return useMutation({
    mutationFn: ({ id }) => deleteScheduledTask(id),
    onMutate: async ({ id }) => {
      await queryClient.cancelQueries({ queryKey: key });
      const list = (queryClient.getQueryData(key) || {}).tasks || EMPTY;
      const index = list.findIndex((t) => t.id === id);
      queryClient.setQueryData(key, (data) => withoutTask(data, id));
      return { removed: index >= 0 ? list[index] : null, index };
    },
    onError: (error, { id }, context) => {
      if (!context || !context.removed) return;
      queryClient.setQueryData(key, (data) => {
        if (!data) return data;
        const tasks = (data.tasks || []).slice();
        if (tasks.some((t) => t.id === id)) return data;
        tasks.splice(Math.min(context.index, tasks.length), 0, context.removed);
        return { ...data, tasks };
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: key });
      queryClient.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed(userId) });
    },
  });
}

/** mutateAsync({ id }) resolves with { run_id }. */
export function useRunScheduledTaskNow() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id }) => runScheduledTaskNow(id),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: qk.scheduledTasks(userId) });
      queryClient.invalidateQueries({ queryKey: qk.scheduledTaskRuns(userId) });
      queryClient.invalidateQueries({ queryKey: qk.scheduledTaskRunFeed(userId) });
    },
  });
}

/**
 * Next three runs and the human text for a schedule, from the server. The schedule is debounced so typing a
 * cron does not send a request per key. `schedule` null keeps it idle. An invalid schedule (HTTP 400) arrives as `error.detail`.
 */
export function useSchedulePreview(schedule, { delay = 400 } = {}) {
  const { enabledBase } = useUserId();
  const json = schedule ? JSON.stringify(schedule) : null;
  const [settled, setSettled] = useState(json);
  useEffect(() => {
    if (json === null) {
      setSettled(null);
      return undefined;
    }
    const timer = setTimeout(() => setSettled(json), delay);
    return () => clearTimeout(timer);
  }, [json, delay]);
  const query = useQuery({
    queryKey: qk.scheduledTaskPreview(settled),
    enabled: enabledBase && settled !== null && settled === json,
    queryFn: ({ signal }) => previewSchedule(JSON.parse(settled), signal),
    retry: false,
    staleTime: 60 * 1000,
  });
  return { ...query, pending: json !== null && settled !== json };
}
