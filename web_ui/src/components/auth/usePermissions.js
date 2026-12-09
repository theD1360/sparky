import { useMemo } from 'react';
import { useAuth } from './AuthProvider';
import { hasAnyPermission, hasPermission } from '../../utils/permissions';

/** `{ can(permission), canAny(permissions?) }` for the signed-in user. */
export function usePermissions() {
  const { user } = useAuth();
  return useMemo(
    () => ({
      can: (permission) => hasPermission(user, permission),
      canAny: (permissions) => hasAnyPermission(user, permissions),
    }),
    [user]
  );
}

export default usePermissions;
