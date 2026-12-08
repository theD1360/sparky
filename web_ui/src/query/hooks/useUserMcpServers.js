import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchUserMcpServers,
  createUserMcpServer,
  updateUserMcpServer,
  deleteUserMcpServer,
  reloadUserMcp,
  testUserMcpServer,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

/**
 * System and personal MCP servers of the signed-in user. `enabled` lets a screen load the list only
 * while it is visible (the Tools tab of the settings dialog).
 */
export function useUserMcpServers({ enabled = true } = {}) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  const query = useQuery({
    queryKey: qk.userMcpServers(userId),
    enabled: Boolean(enabled && userId && token),
    queryFn: () => fetchUserMcpServers(userId),
  });
  const data = query.data;
  return {
    ...query,
    system: (data && data.system) || EMPTY,
    extra: (data && data.extra) || EMPTY,
    /** Servers shared by the user's teams (read-only here; managed under Teams). */
    team: (data && data.team) || EMPTY,
    builtinTools: (data && data.builtin_tools) || EMPTY,
  };
}

/** Shared plumbing: call the API with the user id and refetch the list when the call settles. */
function useUserMcpMutation(request, options = {}) {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const queryClient = useQueryClient();
  const key = qk.userMcpServers(userId);
  return useMutation({
    mutationFn: (variables) => request(userId, variables),
    ...(options.optimistic
      ? {
          onMutate: async (variables) => {
            await queryClient.cancelQueries({ queryKey: key });
            const previous = queryClient.getQueryData(key);
            queryClient.setQueryData(key, (data) => options.optimistic(data, variables));
            return { previous };
          },
          onError: (error, variables, context) => {
            if (context && context.previous !== undefined) queryClient.setQueryData(key, context.previous);
          },
        }
      : {}),
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/** mutate(payload) with { name, url, transport, bearerToken, description } */
export const useAddUserMcpServer = () => useUserMcpMutation((userId, payload) => createUserMcpServer(userId, payload));

/** mutate({ name, payload }) */
export const useUpdateUserMcpServer = () =>
  useUserMcpMutation((userId, { name, payload }) => updateUserMcpServer(userId, name, payload));

/** mutate({ name }); the row disappears at once and comes back if the server refuses. */
export const useDeleteUserMcpServer = () =>
  useUserMcpMutation((userId, { name }) => deleteUserMcpServer(userId, name), {
    optimistic: (data, { name }) =>
      data ? { ...data, extra: (data.extra || []).filter((s) => s.name !== name) } : data,
  });

/** mutate() reloads the user's MCP toolchain, then the list is refetched. */
export const useReloadUserMcp = () => useUserMcpMutation((userId) => reloadUserMcp(userId));

/** mutate(payload) with { url, transport, bearerToken?, name?, description?, server_name? }; nothing is saved, so no refetch. */
export function useTestUserMcpServer() {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  return useMutation({ mutationFn: (payload) => testUserMcpServer(userId, payload) });
}
