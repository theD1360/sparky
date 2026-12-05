import { runsToNotify, unseenIndicator, hasActiveRun } from './taskRuns';

const run = (id, status, finished) => ({ id, status, finished_at: finished, started_at: finished });

describe('unseenIndicator', () => {
  const seen = Date.parse('2026-01-01T12:00:00Z');
  test('none when nothing finished after the last visit', () => {
    expect(unseenIndicator([run('a', 'failed', '2026-01-01T11:00:00Z')], seen)).toBe('none');
    expect(unseenIndicator([], seen)).toBe('none');
    expect(unseenIndicator(undefined, seen)).toBe('none');
  });
  test('ok for unseen successes, failed when the latest unseen run failed', () => {
    expect(unseenIndicator([run('a', 'succeeded', '2026-01-01T13:00:00Z')], seen)).toBe('ok');
    expect(
      unseenIndicator([run('a', 'failed', '2026-01-01T13:00:00Z'), run('b', 'succeeded', '2026-01-01T14:00:00Z')], seen)
    ).toBe('ok');
    expect(
      unseenIndicator([run('a', 'succeeded', '2026-01-01T13:00:00Z'), run('b', 'timed_out', '2026-01-01T14:00:00Z')], seen)
    ).toBe('failed');
  });
  test('running and skipped runs do not count', () => {
    expect(unseenIndicator([run('a', 'running', '2026-01-01T13:00:00Z'), run('b', 'skipped', '2026-01-01T13:00:00Z')], seen)).toBe('none');
  });
});

describe('runsToNotify', () => {
  test('the first pass only records history', () => {
    const { fresh, notified } = runsToNotify([run('a', 'succeeded', '2026-01-01T10:00:00Z')], new Set(), { initial: true });
    expect(fresh).toEqual([]);
    expect(notified.has('a')).toBe(true);
  });
  test('each terminal run is announced once, oldest first', () => {
    const first = runsToNotify(
      [run('b', 'failed', '2026-01-01T11:00:00Z'), run('a', 'succeeded', '2026-01-01T10:00:00Z'), run('c', 'running')],
      new Set(['old'])
    );
    expect(first.fresh.map((r) => r.id)).toEqual(['a', 'b']);
    const again = runsToNotify([run('a', 'succeeded', '2026-01-01T10:00:00Z')], first.notified);
    expect(again.fresh).toEqual([]);
  });
  test('a run is announced when it finishes, not while it runs', () => {
    const r1 = runsToNotify([run('a', 'running')], new Set());
    expect(r1.fresh).toEqual([]);
    const r2 = runsToNotify([run('a', 'succeeded', '2026-01-01T10:00:00Z')], r1.notified);
    expect(r2.fresh.map((r) => r.id)).toEqual(['a']);
  });
  test('skipped is not announced', () => {
    expect(runsToNotify([run('a', 'skipped', '2026-01-01T10:00:00Z')], new Set()).fresh).toEqual([]);
  });
});

test('hasActiveRun', () => {
  expect(hasActiveRun([run('a', 'queued')])).toBe(true);
  expect(hasActiveRun([run('a', 'failed')])).toBe(false);
  expect(hasActiveRun(undefined)).toBe(false);
});

describe('unseenRunIds', () => {
  test('only finished runs newer than the last visit', () => {
    const { unseenRunIds } = require('./taskRuns');
    const seen = Date.parse('2026-01-01T12:00:00Z');
    const ids = unseenRunIds(
      [run('old', 'succeeded', '2026-01-01T11:00:00Z'), run('new', 'failed', '2026-01-01T13:00:00Z'), run('active', 'running', '2026-01-01T13:00:00Z')],
      seen
    );
    expect([...ids]).toEqual(['new']);
  });
});
