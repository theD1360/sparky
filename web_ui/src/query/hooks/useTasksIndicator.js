import { useEffect, useMemo, useState } from 'react';
import { useScheduledTaskRunFeed } from './useScheduledTasks';
import { useAuth } from '../../components/auth/AuthProvider';
import { readLastSeen, unseenIndicator, unseenRunIds } from '../../utils/taskRuns';

function useUnseenState() {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const { runs } = useScheduledTaskRunFeed();
  const [lastSeen, setLastSeen] = useState(() => (userId ? readLastSeen(userId) : 0));
  return { userId, runs, lastSeen, setLastSeen };
}

function useLastSeen(onTasksPage) {
  const { userId, runs, lastSeen, setLastSeen } = useUnseenState();
  useEffect(() => {
    setLastSeen(userId ? readLastSeen(userId) : 0);
  }, [userId, onTasksPage, runs, setLastSeen]);
  return { runs, lastSeen };
}

/**
 * The sidebar's Tasks dot: 'none', 'ok' or 'failed' (see unseenIndicator). `onTasksPage` hides it while the
 * page is open (the page itself marks the runs as seen).
 */
export function useTasksIndicator({ onTasksPage = false } = {}) {
  const { runs, lastSeen } = useLastSeen(onTasksPage);
  return onTasksPage ? 'none' : unseenIndicator(runs, lastSeen);
}

/** Ids of the finished runs not seen yet (empty on the Tasks page): the Scheduled chat group's dot. */
export function useUnseenRunIds({ onTasksPage = false } = {}) {
  const { runs, lastSeen } = useLastSeen(onTasksPage);
  return useMemo(() => (onTasksPage ? new Set() : unseenRunIds(runs, lastSeen)), [onTasksPage, runs, lastSeen]);
}
