import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchAdminPermissions,
  fetchAdminRoles,
  createAdminRole,
  updateAdminRole,
  deleteAdminRole,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const NONE = [];

/** `enabled: false` waits (the caller may not hold roles.manage: the endpoints would answer 403). */
function useRolesQuery(queryKey, queryFn, select, { enabled = true } = {}) {
  const { token } = useAuth();
  const query = useQuery({ queryKey, queryFn, enabled: Boolean(enabled && token) });
  return { ...query, items: query.data ? select(query.data) : NONE };
}

/** Every role (site and team): `{ id, name, description, scope, builtin, permissions, user_count }`. */
export const useAdminRoles = (options) =>
  useRolesQuery(qk.admin.roles(), fetchAdminRoles, (d) => d.roles || NONE, options);

/** The permission catalog: `{ name, scope, description }`. */
export const useAdminPermissions = (options) =>
  useRolesQuery(qk.admin.permissions(), fetchAdminPermissions, (d) => d.permissions || NONE, options);

/** A mutation that refetches roles and users (a rename or delete changes both) when it settles. */
function useRoleMutation(mutationFn) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.admin.roles() }),
        queryClient.invalidateQueries({ queryKey: qk.admin.users() }),
      ]),
  });
}

/** mutate({ id, body }); no id creates a role. */
export const useSaveAdminRole = () =>
  useRoleMutation(({ id, body }) => (id ? updateAdminRole(id, body) : createAdminRole(body)));

/** mutate(id) */
export const useDeleteAdminRole = () => useRoleMutation((id) => deleteAdminRole(id));
