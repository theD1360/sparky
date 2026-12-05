/** Helpers for scheduled task runs: statuses, the unseen-run marker and the toast rule. */

export const ACTIVE_STATUSES = ['queued', 'running'];
/** Statuses that end a run and are worth telling the user about. */
export const NOTIFY_STATUSES = ['succeeded', 'failed', 'timed_out'];
export const FAILED_STATUSES = ['failed', 'timed_out'];

export const STATUS_LABELS = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  timed_out: 'Timed out',
  skipped: 'Skipped',
};

export const isActiveRun = (run) => Boolean(run) && ACTIVE_STATUSES.includes(run.status);
export const isFailedRun = (run) => Boolean(run) && FAILED_STATUSES.includes(run.status);
export const hasActiveRun = (runs) => Array.isArray(runs) && runs.some(isActiveRun);

const runTime = (run) => {
  const t = Date.parse(run.finished_at || run.started_at || run.scheduled_for || '');
  return Number.isNaN(t) ? 0 : t;
};

const seenKey = (userId) => `sparky_tasks_last_seen:${userId}`;

/** When the user last looked at the Tasks page (ms); 0 when never or when storage is unavailable. */
export function readLastSeen(userId) {
  try {
    const value = Number(localStorage.getItem(seenKey(userId)));
    return Number.isFinite(value) ? value : 0;
  } catch (error) {
    return 0;
  }
}

export function writeLastSeen(userId, ms = Date.now()) {
  try {
    localStorage.setItem(seenKey(userId), String(ms));
  } catch (error) {
    // Private mode: the dot simply stays until the next visit.
  }
}

/**
 * The sidebar dot: 'none', 'ok' (finished runs not seen yet) or 'failed' (the latest of them failed).
 * @param {Array} runs - Recent runs, any order
 * @param {number} lastSeen - ms
 */
export function unseenRuns(runs, lastSeen) {
  return (Array.isArray(runs) ? runs : [])
    .filter((r) => NOTIFY_STATUSES.includes(r.status) && runTime(r) > lastSeen)
    .sort((a, b) => runTime(b) - runTime(a));
}

/** Ids of the finished runs the user has not looked at yet (the Scheduled chat group's dot). */
export const unseenRunIds = (runs, lastSeen) => new Set(unseenRuns(runs, lastSeen).map((r) => r.id));

export function unseenIndicator(runs, lastSeen) {
  const unseen = unseenRuns(runs, lastSeen);
  if (unseen.length === 0) return 'none';
  return isFailedRun(unseen[0]) ? 'failed' : 'ok';
}

/**
 * Which runs to announce. `notified` is the set of run ids already handled; the first load of the feed
 * must be passed through with `initial: true` so history does not toast. Returns the new runs to show and
 * the updated set (a new Set; the input is not changed).
 */
export function runsToNotify(runs, notified, { initial = false } = {}) {
  const next = new Set(notified);
  const fresh = [];
  (Array.isArray(runs) ? runs : []).forEach((run) => {
    if (!NOTIFY_STATUSES.includes(run.status) || next.has(run.id)) return;
    next.add(run.id);
    if (!initial) fresh.push(run);
  });
  return { fresh: fresh.sort((a, b) => runTime(a) - runTime(b)), notified: next };
}
