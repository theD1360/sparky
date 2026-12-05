/**
 * The schedule builder's state and its translation to and from the API's `schedule` object
 * ({ kind: 'cron' | 'once' | 'interval', cron?, run_at?, interval_seconds?, timezone }). Pure, no React.
 */

export const PRESETS = [
  { id: 'hourly', label: 'Hourly' },
  { id: 'daily', label: 'Daily' },
  { id: 'weekdays', label: 'Weekdays' },
  { id: 'weekly', label: 'Weekly' },
  { id: 'monthly', label: 'Monthly' },
  { id: 'once', label: 'Once' },
  { id: 'custom', label: 'Custom cron' },
];

export const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

/** The browser's IANA zone (UTC when it cannot be told). */
export function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch (error) {
    return 'UTC';
  }
}

export function defaultScheduleState(over = {}) {
  return {
    preset: 'daily',
    time: '09:00',
    weekday: 1,
    monthDay: 1,
    onceAt: '', // 'YYYY-MM-DDTHH:mm' wall-clock time in `timezone`
    cron: '0 9 * * *',
    timezone: browserTimezone(),
    interval: null, // a schedule created elsewhere (the agent) that has no preset; kept as it is
    ...over,
  };
}

const pad = (n) => String(n).padStart(2, '0');

function splitTime(time) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(time || '');
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour > 23 || minute > 59) return null;
  return { hour, minute };
}

/** Wall-clock parts of an instant in a zone. */
function zonedParts(ms, timezone) {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).formatToParts(new Date(ms));
  const get = (type) => Number(parts.find((p) => p.type === type).value);
  return { y: get('year'), mo: get('month'), d: get('day'), h: get('hour'), mi: get('minute'), s: get('second') };
}

/** 'YYYY-MM-DDTHH:mm' wall-clock time in `timezone` to an ISO instant (UTC); null when it is not a date. */
export function zonedLocalToIso(local, timezone) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(local || '');
  if (!match) return null;
  const [y, mo, d, h, mi] = match.slice(1).map(Number);
  const wall = Date.UTC(y, mo - 1, d, h, mi);
  try {
    // Two passes settle the zone's offset at that instant (also across a DST change).
    let guess = wall;
    for (let i = 0; i < 2; i += 1) {
      const p = zonedParts(guess, timezone);
      guess += wall - Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi, p.s);
    }
    return new Date(guess).toISOString();
  } catch (error) {
    return null;
  }
}

/** An ISO instant to 'YYYY-MM-DDTHH:mm' wall-clock time in `timezone`. */
export function isoToZonedLocal(iso, timezone) {
  const ms = new Date(iso).getTime();
  if (Number.isNaN(ms)) return '';
  try {
    const p = zonedParts(ms, timezone);
    return `${p.y}-${pad(p.mo)}-${pad(p.d)}T${pad(p.h)}:${pad(p.mi)}`;
  } catch (error) {
    return '';
  }
}

/**
 * The cron expression of a preset (five fields), or null while its inputs are incomplete.
 * `once` has no cron.
 */
export function cronFor(state) {
  const { preset } = state;
  if (preset === 'custom') return (state.cron || '').trim().replace(/\s+/g, ' ');
  const t = splitTime(state.time);
  if (!t || preset === 'once' || preset === 'interval') return null;
  switch (preset) {
    case 'hourly':
      return `${t.minute} * * * *`;
    case 'daily':
      return `${t.minute} ${t.hour} * * *`;
    case 'weekdays':
      return `${t.minute} ${t.hour} * * 1-5`;
    case 'weekly':
      return `${t.minute} ${t.hour} * * ${Number(state.weekday)}`;
    case 'monthly':
      return `${t.minute} ${t.hour} ${Number(state.monthDay)} * *`;
    default:
      return null;
  }
}

/**
 * Builder state to the API schedule. Resolves `{ schedule, error }`: exactly one is null. Only shape
 * problems are caught here; whether a cron is acceptable (minimum gap, syntax) is the server's call and
 * comes back from the preview endpoint.
 */
export function buildSchedule(state, now = Date.now()) {
  const timezone = state.timezone || browserTimezone();
  if (state.preset === 'interval' && state.interval) return { schedule: state.interval, error: null };
  if (state.preset === 'once') {
    if (!state.onceAt) return { schedule: null, error: 'Pick a date and time.' };
    const iso = zonedLocalToIso(state.onceAt, timezone);
    if (!iso) return { schedule: null, error: 'That date and time is not valid.' };
    if (new Date(iso).getTime() <= now) return { schedule: null, error: 'Pick a time in the future.' };
    return { schedule: { kind: 'once', run_at: iso, timezone }, error: null };
  }
  if (state.preset !== 'custom' && !splitTime(state.time)) {
    return { schedule: null, error: 'Pick a time.' };
  }
  const cron = cronFor(state);
  if (!cron) return { schedule: null, error: 'Enter a cron expression.' };
  if (cron.split(' ').length !== 5) {
    return { schedule: null, error: 'A cron expression has five fields: minute, hour, day, month, weekday.' };
  }
  return { schedule: { kind: 'cron', cron, timezone }, error: null };
}

/** An API schedule back into builder state (for editing). Unknown shapes fall back to custom cron. */
export function stateFromSchedule(schedule) {
  const base = defaultScheduleState();
  if (!schedule) return base;
  const timezone = schedule.timezone || base.timezone;
  if (schedule.kind === 'once') {
    return { ...base, preset: 'once', timezone, onceAt: isoToZonedLocal(schedule.run_at, timezone) };
  }
  if (schedule.kind === 'interval') {
    return { ...base, preset: 'interval', timezone, interval: schedule };
  }
  const cron = (schedule.cron || '').trim().replace(/\s+/g, ' ');
  const custom = { ...base, preset: 'custom', cron, timezone };
  const m = /^(\d{1,2}) (\d{1,2}|\*) (\d{1,2}|\*) \* (\d|1-5|\*)$/.exec(cron);
  if (!m) return custom;
  const [, minute, hour, dom, dow] = m;
  const time = hour === '*' ? `00:${pad(minute)}` : `${pad(hour)}:${pad(minute)}`;
  const same = (preset, extra = {}) => {
    const next = { ...base, preset, timezone, time, cron, ...extra };
    return cronFor(next) === cron ? next : custom;
  };
  if (hour === '*' && dom === '*' && dow === '*') return same('hourly');
  if (hour === '*') return custom;
  if (dom === '*' && dow === '*') return same('daily');
  if (dom === '*' && dow === '1-5') return same('weekdays');
  if (dom === '*' && /^\d$/.test(dow)) return same('weekly', { weekday: Number(dow) });
  if (dow === '*' && /^\d+$/.test(dom)) return same('monthly', { monthDay: Number(dom) });
  return custom;
}

/** Three starter tasks for the empty state; each prefills the dialog. */
export const EXAMPLE_TASKS = [
  {
    id: 'briefing',
    name: 'Morning briefing',
    description: 'Every weekday at 8:00',
    prompt:
      'Prepare a short briefing for my day: anything in memory that is due or in progress, and open questions I should settle today.',
    schedule: { preset: 'weekdays', time: '08:00' },
  },
  {
    id: 'review',
    name: 'Weekly review',
    description: 'Mondays at 9:00',
    prompt:
      'Review what we worked on last week using memory and recent chats. Summarise the outcomes, loose ends and suggested priorities for this week.',
    schedule: { preset: 'weekly', weekday: 1, time: '09:00' },
  },
  {
    id: 'digest',
    name: 'Monthly memory tidy-up',
    description: 'The 1st of each month at 7:30',
    prompt:
      'Look through what you remember about me and my projects. List anything outdated or duplicated so I can clean it up.',
    schedule: { preset: 'monthly', monthDay: 1, time: '07:30' },
  },
];
