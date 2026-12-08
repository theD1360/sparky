import React from 'react';
import { renderHook, act, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import { useOAuthApps, useDisconnectOAuthApp, useSetOAuthAppCanTeach } from './useOAuth';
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
const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const apps = () => [
  { client_id: 'a', client_name: 'Alpha', scopes: ['chat'], created_at: '2026-01-01T00:00:00Z', last_used_at: null },
  { client_id: 'b', client_name: 'Beta', scopes: [], created_at: '2026-01-02T00:00:00Z', last_used_at: null },
  { client_id: 'c', client_name: 'Gamma', scopes: [], created_at: '2026-01-03T00:00:00Z', last_used_at: null },
];
const ids = (client) => client.getQueryData(qk.oauthApps('u1')).apps.map((a) => a.client_id);

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchOAuthApps.mockResolvedValue({ apps: apps() });
});

describe('connected apps hooks', () => {
  test('useOAuthApps exposes the list', async () => {
    const client = makeClient();
    const { result } = renderHook(() => useOAuthApps(), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.apps).toHaveLength(3));
  });

  test('disconnect removes the row at once and the list is refetched afterwards', async () => {
    const client = makeClient();
    client.setQueryData(qk.oauthApps('u1'), { apps: apps() });
    const gate = deferred();
    api.deleteOAuthApp.mockReturnValue(gate.promise);
    const spy = jest.spyOn(client, 'invalidateQueries');
    const { result } = renderHook(() => useDisconnectOAuthApp(), { wrapper: wrapperFor(client) });
    let promise;
    act(() => {
      promise = result.current.mutateAsync({ clientId: 'b' });
    });
    await waitFor(() => expect(ids(client)).toEqual(['a', 'c']));
    await act(async () => {
      gate.resolve({ ok: true });
      await promise;
    });
    expect(api.deleteOAuthApp).toHaveBeenCalledWith('b');
    expect(spy).toHaveBeenCalledWith({ queryKey: qk.oauthApps('u1') });
    expect(ids(client)).toEqual(['a', 'c']);
  });

  test('a refused disconnect puts the app back at its old position', async () => {
    const client = makeClient();
    client.setQueryData(qk.oauthApps('u1'), { apps: apps() });
    const gate = deferred();
    api.deleteOAuthApp.mockReturnValue(gate.promise);
    // The settle-time refetch is held back so the rollback itself is what is observed.
    api.fetchOAuthApps.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useDisconnectOAuthApp(), { wrapper: wrapperFor(client) });
    let promise;
    act(() => {
      promise = result.current.mutateAsync({ clientId: 'b' }).catch((e) => e);
    });
    await waitFor(() => expect(ids(client)).toEqual(['a', 'c']));
    await act(async () => {
      gate.reject(new Error('nope'));
      await promise;
    });
    expect(ids(client)).toEqual(['a', 'b', 'c']);
  });

  test('another in-flight removal survives a rollback', async () => {
    const client = makeClient();
    client.setQueryData(qk.oauthApps('u1'), { apps: apps() });
    const first = deferred();
    const second = deferred();
    api.deleteOAuthApp.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    api.fetchOAuthApps.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(
      () => ({ one: useDisconnectOAuthApp(), two: useDisconnectOAuthApp() }),
      { wrapper: wrapperFor(client) }
    );
    let p1;
    act(() => {
      p1 = result.current.one.mutateAsync({ clientId: 'a' }).catch((e) => e);
    });
    await waitFor(() => expect(ids(client)).toEqual(['b', 'c']));
    act(() => {
      result.current.two.mutateAsync({ clientId: 'c' });
    });
    await waitFor(() => expect(ids(client)).toEqual(['b']));
    await act(async () => {
      first.reject(new Error('nope'));
      await p1;
    });
    expect(ids(client)).toEqual(['a', 'b']);
  });
});

describe('app learning switch', () => {
  const flags = (client) => client.getQueryData(qk.oauthApps('u1')).apps.map((a) => !!a.can_teach);

  test('flips at once, calls the API and refetches when settled', async () => {
    const client = makeClient();
    client.setQueryData(qk.oauthApps('u1'), { apps: apps() });
    const gate = deferred();
    api.updateOAuthApp.mockReturnValue(gate.promise);
    const spy = jest.spyOn(client, 'invalidateQueries');
    const { result } = renderHook(() => useSetOAuthAppCanTeach(), { wrapper: wrapperFor(client) });
    let promise;
    act(() => {
      promise = result.current.mutateAsync({ clientId: 'b', canTeach: true });
    });
    await waitFor(() => expect(flags(client)).toEqual([false, true, false]));
    await act(async () => {
      gate.resolve({});
      await promise;
    });
    expect(api.updateOAuthApp).toHaveBeenCalledWith('b', { can_teach: true });
    expect(spy).toHaveBeenCalledWith({ queryKey: qk.oauthApps('u1') });
  });

  test('a refused change puts the flag back', async () => {
    const client = makeClient();
    client.setQueryData(qk.oauthApps('u1'), { apps: apps() });
    const gate = deferred();
    api.updateOAuthApp.mockReturnValue(gate.promise);
    api.fetchOAuthApps.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useSetOAuthAppCanTeach(), { wrapper: wrapperFor(client) });
    let promise;
    act(() => {
      promise = result.current.mutateAsync({ clientId: 'b', canTeach: true }).catch((e) => e);
    });
    await waitFor(() => expect(flags(client)).toEqual([false, true, false]));
    await act(async () => {
      gate.reject(new Error('nope'));
      await promise;
    });
    expect(flags(client)).toEqual([false, false, false]);
  });
});
