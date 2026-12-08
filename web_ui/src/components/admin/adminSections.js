import McpServersPane from './McpServersPane';
import EnvironmentPane from './EnvironmentPane';
import SystemPane from './SystemPane';
import UsersPane from './UsersPane';
import RolesPane from './RolesPane';
import AdminSkillsPane from './AdminSkillsPane';
import { hasPermission } from '../../utils/permissions';

/** Admin sections in menu order; `permission` is the site permission that opens one. */
export const ADMIN_SECTIONS = [
  { path: 'users', label: 'Users', permission: 'users.view', Component: UsersPane },
  { path: 'roles', label: 'Roles', permission: 'roles.manage', Component: RolesPane },
  { path: 'mcp', label: 'MCP servers', permission: 'mcp.manage', Component: McpServersPane },
  { path: 'skills', label: 'Skills', permission: 'skills.manage', Component: AdminSkillsPane },
  { path: 'settings', label: 'Environment variables', permission: 'settings.manage', Component: EnvironmentPane },
  { path: 'system', label: 'System', permission: 'system.view', Component: SystemPane },
];

export const visibleSections = (user) => ADMIN_SECTIONS.filter((s) => hasPermission(user, s.permission));
