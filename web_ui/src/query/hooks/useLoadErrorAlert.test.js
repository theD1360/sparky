import { renderHook, act } from '@testing-library/react';
import { useLoadErrorAlert } from './useLoadErrorAlert';

const query = (over = {}) => ({
  error: null,
  errorUpdatedAt: 0,
  data: undefined,
  refetch: jest.fn().mockResolvedValue({}),
  ...over,
});

beforeEach(() => {
  jest.spyOn(window, 'alert').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

const render = (initial) =>
  renderHook(({ q }) => useLoadErrorAlert(q, (e) => `Failed: ${e.message}`), { initialProps: { q: initial } });

describe('useLoadErrorAlert', () => {
  test('a failed first load alerts once, even if it keeps failing in the background', () => {
    const { rerender } = render(query());
    rerender({ q: query({ error: new Error('x'), errorUpdatedAt: 1 }) });
    expect(window.alert).toHaveBeenCalledTimes(1);
    expect(window.alert).toHaveBeenCalledWith('Failed: x');
    rerender({ q: query({ error: new Error('x'), errorUpdatedAt: 2 }) });
    expect(window.alert).toHaveBeenCalledTimes(1);
  });

  test('a failing background refetch with stale data stays silent', () => {
    const { rerender } = render(query({ data: [1] }));
    rerender({ q: query({ data: [1], error: new Error('later'), errorUpdatedAt: 5 }) });
    expect(window.alert).not.toHaveBeenCalled();
  });

  test('a failed user-initiated refresh alerts even with data on screen', async () => {
    const q = query({ data: [1] });
    const { result, rerender } = render(q);
    let pending;
    act(() => {
      q.refetch.mockImplementation(() => new Promise(() => {}));
      pending = result.current();
    });
    rerender({ q: { ...q, error: new Error('nope'), errorUpdatedAt: 9 } });
    expect(window.alert).toHaveBeenCalledWith('Failed: nope');
    expect(pending).toBeInstanceOf(Promise);
  });
});
