/** Site permissions, as returned in `user.permissions` by `GET /api/auth/me`. */
export const SITE_PERMISSIONS = [
  'users.view',
  'users.manage',
  'roles.manage',
  'teams.manage',
  'invites.manage',
  'mcp.manage',
  'skills.manage',
  'settings.manage',
  'system.view',
  'audit.view',
];

/**
 * Does the user hold `permission`? An account loaded without a `permissions` list (an older server)
 * falls back to the `admin` role, which has every permission.
 */
export function hasPermission(user, permission) {
  if (!user) return false;
  if (Array.isArray(user.permissions)) return user.permissions.includes(permission);
  return Array.isArray(user.roles) && user.roles.includes('admin');
}

/** True when the user holds at least one of `permissions` (default: any site permission). */
export function hasAnyPermission(user, permissions = SITE_PERMISSIONS) {
  return permissions.some((permission) => hasPermission(user, permission));
}
