import React from 'react';
import { renderHook, act, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as api from '../../services/api';
import { useChats } from './useChats';
import { useRenameChat, useDeleteChat, useArchiveChat, useSetChatLearning, useSetChatSpeaker } from './useChatMutations';
import { useClearCacheOnUserChange } from '../QueryProvider';
import { applyResourceEvent } from '../resourceEvents';
import { qk } from '../keys';

jest.mock('../../services/api');
jest.mock('../../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 'token' }),
}));

const makeClient = () =>
  new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: 30000 }, mutations: { retry: false } },
  });

const wrapperFor = (client) =>
  function Wrapper({ children }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };

const seed = () => [
  { chat_id: 'a', chat_name: 'Alpha', archived: false },
  { chat_id: 'b', chat_name: 'Beta', archived: false },
];

const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const names = (client) => client.getQueryData(qk.chats.active('u1')).map((c) => c.chat_name);

beforeEach(() => {
  jest.resetAllMocks();
  // The settle-time refetch of the list returns whatever the "server" holds.
  api.fetchUserChats.mockResolvedValue({ chats: seed() });
});

describe('chat mutations', () => {
  test('rename is optimistic, then rolled back when the server refuses', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const call = deferred();
    api.updateChatName.mockReturnValue(call.promise);
    const { result } = renderHook(() => useRenameChat(), { wrapper: wrapperFor(client) });

    let outcome;
    act(() => {
      outcome = result.current.mutateAsync({ chatId: 'a', name: 'Renamed' }).catch((e) => e);
    });
    await waitFor(() => expect(names(client)).toEqual(['Renamed', 'Beta']));
    expect(api.updateChatName).toHaveBeenCalledWith('u1', 'a', 'Renamed');

    await act(async () => {
      call.reject(new api.ApiError('nope', 500));
      await outcome;
    });
    await waitFor(() => expect(names(client)).toEqual(['Alpha', 'Beta']));
  });

  test('rename keeps the new name when the server accepts and refetches', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    api.updateChatName.mockResolvedValue();
    api.fetchUserChats.mockResolvedValue({
      chats: [{ chat_id: 'a', chat_name: 'Renamed' }, { chat_id: 'b', chat_name: 'Beta' }],
    });
    const { result } = renderHook(() => useRenameChat(), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ chatId: 'a', name: 'Renamed' });
    });
    await waitFor(() => expect(names(client)).toEqual(['Renamed', 'Beta']));
  });

  test('delete removes the row at once and puts it back on error', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const call = deferred();
    api.deleteChat.mockReturnValue(call.promise);
    const { result } = renderHook(() => useDeleteChat(), { wrapper: wrapperFor(client) });

    let outcome;
    act(() => {
      outcome = result.current.mutateAsync({ chatId: 'a' }).catch((e) => e);
    });
    await waitFor(() => expect(names(client)).toEqual(['Beta']));

    await act(async () => {
      call.reject(new api.ApiError('nope', 500));
      await outcome;
    });
    await waitFor(() => expect(names(client)).toEqual(['Alpha', 'Beta']));
  });

  test('delete success drops the chat entries and the settle refetch converges on the server list', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    client.setQueryData(qk.chat('u1', 'a'), { cached: true });
    api.deleteChat.mockResolvedValue(true);
    api.fetchUserChats.mockResolvedValue({ chats: [seed()[1]] });
    const { result } = renderHook(() => ({ chats: useChats(), del: useDeleteChat() }), {
      wrapper: wrapperFor(client),
    });
    await act(async () => {
      await result.current.del.mutateAsync({ chatId: 'a' });
    });
    expect(client.getQueryData(qk.chat('u1', 'a'))).toBeUndefined();
    await waitFor(() => expect(api.fetchUserChats).toHaveBeenCalledWith('u1', false));
    await waitFor(() => expect(result.current.chats.active.map((c) => c.chat_id)).toEqual(['b']));
  });

  test('archive moves the row between the two caches at once', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    client.setQueryData(qk.chats.archived('u1'), [{ chat_id: 'z', chat_name: 'Zed', archived: true }]);
    const call = deferred();
    api.archiveChat.mockReturnValue(call.promise);
    const { result } = renderHook(() => useArchiveChat(), { wrapper: wrapperFor(client) });
    act(() => {
      result.current.mutate({ chatId: 'a' });
    });
    await waitFor(() =>
      expect(client.getQueryData(qk.chats.archived('u1')).map((c) => c.chat_id)).toEqual(['a', 'z'])
    );
    expect(client.getQueryData(qk.chats.active('u1')).map((c) => c.chat_id)).toEqual(['b']);
    expect(client.getQueryData(qk.chats.archived('u1'))[0].archived).toBe(true);
    await act(async () => {
      call.resolve(true);
    });
  });

  test('archive with the archived list not loaded just removes the row from active', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const call = deferred();
    api.archiveChat.mockReturnValue(call.promise);
    const { result } = renderHook(() => useArchiveChat(), { wrapper: wrapperFor(client) });
    act(() => {
      result.current.mutate({ chatId: 'a' });
    });
    await waitFor(() => expect(client.getQueryData(qk.chats.active('u1')).map((c) => c.chat_id)).toEqual(['b']));
    expect(client.getQueryData(qk.chats.archived('u1'))).toBeUndefined();
    await act(async () => {
      call.resolve(true);
    });
  });

  test('a failed archive moves the row back to its old place', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    client.setQueryData(qk.chats.archived('u1'), []);
    const call = deferred();
    api.archiveChat.mockReturnValue(call.promise);
    const { result } = renderHook(() => useArchiveChat(), { wrapper: wrapperFor(client) });
    let outcome;
    act(() => {
      outcome = result.current.mutateAsync({ chatId: 'a' }).catch((e) => e);
    });
    await waitFor(() => expect(client.getQueryData(qk.chats.archived('u1'))).toHaveLength(1));
    await act(async () => {
      call.reject(new api.ApiError('nope', 500));
      await outcome;
    });
    expect(client.getQueryData(qk.chats.active('u1')).map((c) => c.chat_id)).toEqual(['a', 'b']);
    expect(client.getQueryData(qk.chats.archived('u1'))).toEqual([]);
  });

  test('a failed rename does not undo a delete that is still in flight', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const rename = deferred();
    const del = deferred();
    api.updateChatName.mockReturnValue(rename.promise);
    api.deleteChat.mockReturnValue(del.promise);
    // The settle refetch must not paper over a wrong rollback: keep the server list pending.
    api.fetchUserChats.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => ({ rn: useRenameChat(), del: useDeleteChat() }), {
      wrapper: wrapperFor(client),
    });
    let renameOutcome;
    act(() => {
      renameOutcome = result.current.rn.mutateAsync({ chatId: 'a', name: 'Renamed' }).catch((e) => e);
    });
    await waitFor(() => expect(names(client)).toEqual(['Renamed', 'Beta']));
    act(() => {
      result.current.del.mutate({ chatId: 'b' });
    });
    await waitFor(() => expect(names(client)).toEqual(['Renamed']));

    await act(async () => {
      rename.reject(new api.ApiError('nope', 500));
      await renameOutcome;
    });
    expect(names(client)).toEqual(['Alpha']); // A restored, B still gone
    await act(async () => {
      del.resolve(true);
    });
  });

  test('a failed delete puts the row back at its old position among other edits', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), [...seed(), { chat_id: 'c', chat_name: 'Gamma', archived: false }]);
    api.fetchUserChats.mockReturnValue(new Promise(() => {}));
    const delB = deferred();
    const delC = deferred();
    api.deleteChat.mockImplementation((u, id) => (id === 'b' ? delB.promise : delC.promise));
    const { result } = renderHook(() => ({ a: useDeleteChat(), b: useDeleteChat() }), { wrapper: wrapperFor(client) });
    let outB;
    act(() => {
      outB = result.current.a.mutateAsync({ chatId: 'b' }).catch((e) => e);
    });
    await waitFor(() => expect(names(client)).toEqual(['Alpha', 'Gamma']));
    act(() => {
      result.current.b.mutate({ chatId: 'c' });
    });
    await waitFor(() => expect(names(client)).toEqual(['Alpha']));
    await act(async () => {
      delB.reject(new api.ApiError('nope', 500));
      await outB;
    });
    expect(names(client)).toEqual(['Alpha', 'Beta']);
    await act(async () => {
      delC.resolve(true);
    });
  });
});

describe('learning toggle', () => {
  const flags = (client) => client.getQueryData(qk.chats.active('u1')).map((c) => c.learning_enabled);

  test('is optimistic, then rolled back when the server refuses', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const call = deferred();
    api.setChatLearning.mockReturnValue(call.promise);
    const { result } = renderHook(() => useSetChatLearning(), { wrapper: wrapperFor(client) });

    let outcome;
    act(() => {
      outcome = result.current.mutateAsync({ chatId: 'a', enabled: false }).catch((e) => e);
    });
    await waitFor(() => expect(flags(client)).toEqual([false, undefined]));
    expect(api.setChatLearning).toHaveBeenCalledWith('u1', 'a', false);

    await act(async () => {
      call.reject(new api.ApiError('nope', 500));
      await outcome;
    });
    await waitFor(() => expect(flags(client)).toEqual([undefined, undefined]));
  });
});

describe('speaker', () => {
  const speakers = (client) => client.getQueryData(qk.chats.active('u1')).map((c) => c.speaker);

  test('is optimistic (trimmed, empty clears), then rolled back when the server refuses', async () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const call = deferred();
    api.setChatSpeaker.mockReturnValue(call.promise);
    const { result } = renderHook(() => useSetChatSpeaker(), { wrapper: wrapperFor(client) });

    let outcome;
    act(() => {
      outcome = result.current.mutateAsync({ chatId: 'a', speaker: '  Cla(ude) ' }).catch((e) => e);
    });
    await waitFor(() => expect(speakers(client)).toEqual(['Claude', undefined]));
    expect(api.setChatSpeaker).toHaveBeenCalledWith('u1', 'a', '  Cla(ude) ');

    await act(async () => {
      call.reject(new api.ApiError('nope', 500));
      await outcome;
    });
    await waitFor(() => expect(speakers(client)).toEqual([undefined, undefined]));
  });
});

describe('chat list queries', () => {
  test('active chats are fetched without archived ones; archived are fetched lazily on first open', async () => {
    const client = makeClient();
    api.fetchUserChats.mockImplementation(async (userId, includeArchived) => ({
      chats: includeArchived ? [...seed(), { chat_id: 'z', chat_name: 'Zed', archived: true }] : seed(),
    }));
    const { result, rerender } = renderHook(({ open }) => useChats({ archivedOpen: open }), {
      wrapper: wrapperFor(client),
      initialProps: { open: false },
    });
    await waitFor(() => expect(result.current.active).toHaveLength(2));
    expect(api.fetchUserChats).toHaveBeenCalledTimes(1);
    expect(api.fetchUserChats).toHaveBeenCalledWith('u1', false);
    expect(result.current.archived).toEqual([]);

    rerender({ open: true });
    await waitFor(() => expect(result.current.archived.map((c) => c.chat_id)).toEqual(['z']));
    expect(api.fetchUserChats).toHaveBeenCalledWith('u1', true, 500);
    expect(result.current.active.map((c) => c.chat_id)).toEqual(['a', 'b']);

    // Collapsing keeps it fresh: one invalidation of the shared prefix refetches both lists.
    rerender({ open: false });
    api.fetchUserChats.mockClear();
    await act(async () => {
      await client.invalidateQueries({ queryKey: qk.chats.all('u1') });
    });
    expect(api.fetchUserChats).toHaveBeenCalledTimes(2);
  });
});

describe('resource events', () => {
  test('a chat event makes the mounted chat list refetch', async () => {
    const client = makeClient();
    api.fetchUserChats.mockResolvedValueOnce({ chats: seed() });
    const { result } = renderHook(() => useChats(), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.active).toHaveLength(2));
    expect(api.fetchUserChats).toHaveBeenCalledTimes(1);

    api.fetchUserChats.mockResolvedValueOnce({ chats: [...seed(), { chat_id: 'c', chat_name: 'Gamma' }] });
    act(() => {
      applyResourceEvent(
        client,
        { type: 'resource_event', data: { resource: 'chat', action: 'created', id: 'c', scope: 'user' }, user_id: 'u1', chat_id: null },
        { userId: 'u1' }
      );
    });
    await waitFor(() => expect(result.current.active).toHaveLength(3));
    expect(api.fetchUserChats).toHaveBeenCalledTimes(2);
  });

  test('an event for another resource does not refetch the chat list', async () => {
    const client = makeClient();
    const { result } = renderHook(() => useChats(), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.active).toHaveLength(2));
    act(() => {
      applyResourceEvent(
        client,
        { type: 'resource_event', data: { resource: 'env', action: 'updated', id: null, scope: 'admin' } },
        { userId: 'u1' }
      );
    });
    expect(api.fetchUserChats).toHaveBeenCalledTimes(1);
  });
});

describe('cache scope', () => {
  test('the cache is cleared when the user signs out or changes', () => {
    const client = makeClient();
    client.setQueryData(qk.chats.active('u1'), seed());
    const { rerender } = renderHook(({ id }) => useClearCacheOnUserChange(client, id), {
      initialProps: { id: 'u1' },
    });
    expect(client.getQueryData(qk.chats.active('u1'))).toBeDefined();
    rerender({ id: null });
    expect(client.getQueryData(qk.chats.active('u1'))).toBeUndefined();

    client.setQueryData(qk.chats.active('u2'), seed());
    rerender({ id: 'u2' }); // signing in from nothing keeps what is there
    expect(client.getQueryData(qk.chats.active('u2'))).toBeDefined();
    rerender({ id: 'u3' }); // switching accounts without a logout in between
    expect(client.getQueryData(qk.chats.active('u2'))).toBeUndefined();
  });
});
