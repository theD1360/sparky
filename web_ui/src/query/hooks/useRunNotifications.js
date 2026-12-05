import { useEffect, useRef } from 'react';
import { useScheduledTaskRunFeed } from './useScheduledTasks';
import { runsToNotify } from '../../utils/taskRuns';
import { useAuth } from '../../components/auth/AuthProvider';

/**
 * Calls `onRun(run)` once for every run that reaches succeeded, failed or timed_out while the app is open.
 * The first feed load only records what already finished, so opening the app never replays history, and
 * the record resets when the account changes. The feed is refreshed by `scheduled_task_run` events.
 */
export function useRunNotifications(onRun) {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const { runs, isSuccess, dataUpdatedAt } = useScheduledTaskRunFeed();
  const state = useRef({ userId: null, notified: new Set(), primed: false });
  const handler = useRef(onRun);
  handler.current = onRun;

  useEffect(() => {
    if (state.current.userId !== userId) state.current = { userId, notified: new Set(), primed: false };
  }, [userId]);

  useEffect(() => {
    if (!isSuccess || !userId) return;
    const current = state.current;
    if (current.userId !== userId) return;
    const { fresh, notified } = runsToNotify(runs, current.notified, { initial: !current.primed });
    current.notified = notified;
    current.primed = true;
    fresh.forEach((run) => handler.current && handler.current(run));
  }, [runs, isSuccess, dataUpdatedAt, userId]);
}
