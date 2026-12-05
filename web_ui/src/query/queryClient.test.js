import { createQueryClient, shouldRetryQuery } from './queryClient';

describe('query client defaults', () => {
  test('lists stay fresh for 30s, window focus refetches, mutations do not retry', () => {
    const defaults = createQueryClient().getDefaultOptions();
    expect(defaults.queries.staleTime).toBe(30000);
    expect(defaults.queries.refetchOnWindowFocus).toBe(true);
    expect(defaults.mutations.retry).toBe(0);
  });

  test('retries once, and never on 401, 403 or 404', () => {
    expect(shouldRetryQuery(0, { status: 500 })).toBe(true);
    expect(shouldRetryQuery(1, { status: 500 })).toBe(false);
    expect(shouldRetryQuery(0, new Error('network'))).toBe(true);
    [401, 403, 404].forEach((status) => expect(shouldRetryQuery(0, { status })).toBe(false));
  });
});
