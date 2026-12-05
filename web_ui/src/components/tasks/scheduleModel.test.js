import {
  buildSchedule,
  cronFor,
  defaultScheduleState,
  isoToZonedLocal,
  stateFromSchedule,
  zonedLocalToIso,
  EXAMPLE_TASKS,
} from './scheduleModel';

const st = (over) => defaultScheduleState({ timezone: 'UTC', ...over });

describe('cronFor', () => {
  test.each([
    [{ preset: 'hourly', time: '09:15' }, '15 * * * *'],
    [{ preset: 'daily', time: '08:30' }, '30 8 * * *'],
    [{ preset: 'weekdays', time: '17:05' }, '5 17 * * 1-5'],
    [{ preset: 'weekly', time: '09:00', weekday: 0 }, '0 9 * * 0'],
    [{ preset: 'weekly', time: '09:00', weekday: 3 }, '0 9 * * 3'],
    [{ preset: 'monthly', time: '07:30', monthDay: 15 }, '30 7 15 * *'],
    [{ preset: 'custom', cron: '  */20   * * * 1-5 ' }, '*/20 * * * 1-5'],
  ])('%j -> %s', (over, cron) => {
    expect(cronFor(st(over))).toBe(cron);
  });

  test('incomplete time gives null', () => {
    expect(cronFor(st({ preset: 'daily', time: '' }))).toBeNull();
  });
});

describe('buildSchedule', () => {
  test('cron presets carry the timezone', () => {
    expect(buildSchedule(st({ preset: 'daily', time: '08:00', timezone: 'America/Chicago' }))).toEqual({
      schedule: { kind: 'cron', cron: '0 8 * * *', timezone: 'America/Chicago' },
      error: null,
    });
  });

  test('custom cron needs five fields', () => {
    expect(buildSchedule(st({ preset: 'custom', cron: '* * *' })).error).toMatch(/five fields/);
    expect(buildSchedule(st({ preset: 'custom', cron: '' })).error).toMatch(/cron expression/);
    expect(buildSchedule(st({ preset: 'custom', cron: '0 9 * * *' })).schedule.cron).toBe('0 9 * * *');
  });

  test('a missing time is an error', () => {
    expect(buildSchedule(st({ preset: 'weekly', time: '' })).error).toMatch(/time/i);
  });

  test('once converts the wall-clock time in the zone to UTC', () => {
    const now = Date.parse('2026-01-01T00:00:00Z');
    const { schedule } = buildSchedule(st({ preset: 'once', onceAt: '2026-07-01T09:00', timezone: 'America/Chicago' }), now);
    expect(schedule).toEqual({ kind: 'once', run_at: '2026-07-01T14:00:00.000Z', timezone: 'America/Chicago' });
  });

  test('once rejects empty and past times', () => {
    const now = Date.parse('2026-08-01T00:00:00Z');
    expect(buildSchedule(st({ preset: 'once', onceAt: '' }), now).error).toMatch(/Pick a date/);
    expect(buildSchedule(st({ preset: 'once', onceAt: '2026-07-01T09:00' }), now).error).toMatch(/future/);
  });

  test('an interval schedule made elsewhere is kept as it is', () => {
    const interval = { kind: 'interval', interval_seconds: 3600, timezone: 'UTC' };
    expect(buildSchedule(stateFromSchedule(interval)).schedule).toEqual(interval);
  });
});

describe('time zone helpers', () => {
  test('winter and summer offsets differ', () => {
    expect(zonedLocalToIso('2026-01-15T09:00', 'America/Chicago')).toBe('2026-01-15T15:00:00.000Z');
    expect(zonedLocalToIso('2026-07-15T09:00', 'America/Chicago')).toBe('2026-07-15T14:00:00.000Z');
  });

  test('round trip', () => {
    const iso = zonedLocalToIso('2026-03-10T22:45', 'Asia/Tokyo');
    expect(isoToZonedLocal(iso, 'Asia/Tokyo')).toBe('2026-03-10T22:45');
  });

  test('bad input gives null or empty', () => {
    expect(zonedLocalToIso('nope', 'UTC')).toBeNull();
    expect(isoToZonedLocal('nope', 'UTC')).toBe('');
  });
});

describe('stateFromSchedule', () => {
  test.each([
    '15 * * * *',
    '30 8 * * *',
    '5 17 * * 1-5',
    '0 9 * * 0',
    '0 9 * * 3',
    '30 7 15 * *',
  ])('a preset cron "%s" is recognised and rebuilds to the same cron', (cron) => {
    const state = stateFromSchedule({ kind: 'cron', cron, timezone: 'UTC' });
    expect(state.preset).not.toBe('custom');
    expect(cronFor(state)).toBe(cron);
  });

  test('anything else is custom cron', () => {
    expect(stateFromSchedule({ kind: 'cron', cron: '*/20 * * * *', timezone: 'UTC' })).toMatchObject({
      preset: 'custom',
      cron: '*/20 * * * *',
    });
  });

  test('once is shown in the task zone', () => {
    const state = stateFromSchedule({ kind: 'once', run_at: '2026-07-01T14:00:00Z', timezone: 'America/Chicago' });
    expect(state).toMatchObject({ preset: 'once', onceAt: '2026-07-01T09:00', timezone: 'America/Chicago' });
  });

  test('the examples build valid cron schedules', () => {
    EXAMPLE_TASKS.forEach((example) => {
      const { schedule, error } = buildSchedule(defaultScheduleState(example.schedule));
      expect(error).toBeNull();
      expect(schedule.cron.split(' ')).toHaveLength(5);
    });
  });
});
