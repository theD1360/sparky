import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchAdminMcpServers,
  createAdminMcpServer,
  updateAdminMcpServer,
  setAdminMcpServerDisabled,
  deleteAdminMcpServer,
  reloadAdminMcpServers,
  reloadAdminServer,
  fetchAdminToolCache,
  fetchAdminEnv,
  updateAdminEnvVar,
  fetchAdminSystem,
  fetchAdminUsers,
  createAdminUser,
  updateAdminUser,
  deleteAdminUser,
  assignAdminRole,
  removeAdminRole,
  setAdminUserRoles,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

/** `enabled` also needs a token: the admin endpoints answer 401 without one. */
function useAdminQuery(queryKey, queryFn, { enabled = true } = {}) {
  const { token } = useAuth();
  return useQuery({ queryKey, queryFn, enabled: Boolean(enabled && token) });
}

export const useAdminMcpServers = (options) => useAdminQuery(qk.admin.mcpServers(), fetchAdminMcpServers, options);
export const useAdminUsers = (options) => useAdminQuery(qk.admin.users(), fetchAdminUsers, options);
export const useAdminEnv = (options) => useAdminQuery(qk.admin.env(), fetchAdminEnv, options);
export const useAdminSystem = (options) => useAdminQuery(qk.admin.system(), fetchAdminSystem, options);
export const useAdminToolCache = (options) => useAdminQuery(qk.admin.toolCache(), fetchAdminToolCache, options);

/** A mutation that refetches the given query keys when it settles. */
function useInvalidatingMutation(mutationFn, keys) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSettled: () => Promise.all(keys.map((queryKey) => queryClient.invalidateQueries({ queryKey }))),
  });
}

const serversAndCache = () => [qk.admin.mcpServers(), qk.admin.toolCache()];

/** mutate({ name, payload, isEdit }) */
export const useSaveAdminMcpServer = () =>
  useInvalidatingMutation(
    ({ name, payload, isEdit }) => (isEdit ? updateAdminMcpServer(name, payload) : createAdminMcpServer(payload)),
    serversAndCache()
  );

/** mutate({ name, disabled }) */
export function useToggleAdminMcpServer() {
  const queryClient = useQueryClient();
  const key = qk.admin.mcpServers();
  return useMutation({
    mutationFn: ({ name, disabled }) => setAdminMcpServerDisabled(name, disabled),
    onMutate: async ({ name, disabled }) => {
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData(key);
      queryClient.setQueryData(key, (data) =>
        data ? { ...data, servers: (data.servers || []).map((s) => (s.name === name ? { ...s, disabled } : s)) } : data
      );
      return { previous };
    },
    onError: (error, variables, context) => {
      if (context && context.previous !== undefined) queryClient.setQueryData(key, context.previous);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/** mutate(name) */
export const useDeleteAdminMcpServer = () => useInvalidatingMutation((name) => deleteAdminMcpServer(name), serversAndCache());

/** mutate() reloads every server's toolchain; resolves with the server's message. */
export const useReloadAdminMcp = () => useInvalidatingMutation(() => reloadAdminMcpServers(), serversAndCache());

/** mutate(name) reloads one server; the answer is `{success, message}`. */
export const useReloadAdminServer = () => useInvalidatingMutation((name) => reloadAdminServer(name), serversAndCache());

/** mutate({ key, value }) */
export const useUpdateAdminEnvVar = () =>
  useInvalidatingMutation(({ key, value }) => updateAdminEnvVar(key, value), [qk.admin.env()]);

/** mutate({ userId, body }); no userId creates a user. */
export const useSaveAdminUser = () =>
  useInvalidatingMutation(
    ({ userId, body }) => (userId ? updateAdminUser(userId, body) : createAdminUser(body)),
    [qk.admin.users()]
  );

/** mutate(userId) */
export const useDeleteAdminUser = () => useInvalidatingMutation((userId) => deleteAdminUser(userId), [qk.admin.users()]);

/** mutate({ userId, role }) */
export const useAssignAdminRole = () =>
  useInvalidatingMutation(({ userId, role }) => assignAdminRole(userId, role), [qk.admin.users()]);

/** mutate({ userId, role }) */
export const useRemoveAdminRole = () =>
  useInvalidatingMutation(({ userId, role }) => removeAdminRole(userId, role), [qk.admin.users()]);

/** mutate({ userId, roles }): replaces the user's site roles in one call. */
export const useSetAdminUserRoles = () =>
  useInvalidatingMutation(({ userId, roles }) => setAdminUserRoles(userId, roles), [qk.admin.users(), qk.admin.roles()]);
