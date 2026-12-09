import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchOAuthPending,
  approveOAuthPending,
  denyOAuthPending,
  fetchOAuthApps,
  deleteOAuthApp,
  updateOAuthApp,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

/**
 * The pending authorization request behind /oauth/consent. A request is single use and short lived, so it
 * is never refetched in the background (a refetch after approval would only show "expired").
 */
export function usePendingOAuthRequest(requestId) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return useQuery({
    queryKey: qk.oauthPending(userId, requestId),
    enabled: Boolean(requestId && userId && token),
    queryFn: () => fetchOAuthPending(requestId),
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
}

/** mutate({ scopes }) resolves with { redirect_url }. The caller navigates the browser there. */
export function useApproveOAuthRequest(requestId) {
  return useMutation({ mutationFn: ({ scopes }) => approveOAuthPending(requestId, scopes) });
}

/** mutate() resolves with { redirect_url }. */
export function useDenyOAuthRequest(requestId) {
  return useMutation({ mutationFn: () => denyOAuthPending(requestId) });
}

/** Apps connected to Sparky's MCP server. `enabled` loads the list only while the screen is visible. */
export function useOAuthApps({ enabled = true } = {}) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  const query = useQuery({
    queryKey: qk.oauthApps(userId),
    enabled: Boolean(enabled && userId && token),
    queryFn: fetchOAuthApps,
  });
  return { ...query, apps: (query.data && query.data.apps) || EMPTY };
}

/** The list without one app (pure, shared by the optimistic edit). */
export const withoutApp = (data, clientId) =>
  data ? { ...data, apps: (data.apps || []).filter((app) => app.client_id !== clientId) } : data;

/**
 * mutate({ clientId }): the row disappears at once. If the server refuses, only that app is put back, at
 * its old position, so another in-flight edit survives; the list is refetched when the call settles.
 */
export function useDisconnectOAuthApp() {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const queryClient = useQueryClient();
  const key = qk.oauthApps(userId);
  return useMutation({
    mutationFn: ({ clientId }) => deleteOAuthApp(clientId),
    onMutate: async ({ clientId }) => {
      await queryClient.cancelQueries({ queryKey: key });
      const before = queryClient.getQueryData(key);
      const list = (before && before.apps) || [];
      const index = list.findIndex((app) => app.client_id === clientId);
      const removed = index >= 0 ? list[index] : null;
      queryClient.setQueryData(key, (data) => withoutApp(data, clientId));
      return { removed, index };
    },
    onError: (error, { clientId }, context) => {
      if (!context || !context.removed) return;
      queryClient.setQueryData(key, (data) => {
        if (!data) return data;
        const apps = data.apps || [];
        if (apps.some((app) => app.client_id === clientId)) return data;
        const next = apps.slice();
        next.splice(Math.min(context.index, next.length), 0, context.removed);
        return { ...data, apps: next };
      });
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/**
 * mutate({ clientId, canTeach }): the switch flips at once; if the server refuses, only that app's flag is
 * put back (another in-flight edit survives). The list is refetched when the call settles.
 */
export function useSetOAuthAppCanTeach() {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const queryClient = useQueryClient();
  const key = qk.oauthApps(userId);
  const setFlag = (clientId, value) =>
    queryClient.setQueryData(key, (data) =>
      data
        ? { ...data, apps: (data.apps || []).map((app) => (app.client_id === clientId ? { ...app, can_teach: value } : app)) }
        : data
    );
  return useMutation({
    mutationFn: ({ clientId, canTeach }) => updateOAuthApp(clientId, { can_teach: canTeach }),
    onMutate: async ({ clientId, canTeach }) => {
      await queryClient.cancelQueries({ queryKey: key });
      const before = queryClient.getQueryData(key);
      const app = ((before && before.apps) || []).find((a) => a.client_id === clientId);
      setFlag(clientId, canTeach);
      return { previous: app ? Boolean(app.can_teach) : !canTeach };
    },
    onError: (error, { clientId }, context) => {
      if (context) setFlag(clientId, context.previous);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}
