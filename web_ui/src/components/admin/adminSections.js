import McpServersPane from './McpServersPane';
import EnvironmentPane from './EnvironmentPane';
import SystemPane from './SystemPane';
import UsersPane from './UsersPane';
import RolesPane from './RolesPane';
import AdminSkillsPane from './AdminSkillsPane';
import TeamsPane from './TeamsPane';
import InvitesPane from './InvitesPane';
import AuditPane from './AuditPane';
import {
  PeopleOutline as UsersIcon,
  ShieldOutlined as RolesIcon,
  GridViewOutlined as TeamsIcon,
  LinkOutlined as InvitesIcon,
  DnsOutlined as McpIcon,
  BoltOutlined as SkillsIcon,
  TuneOutlined as SettingsIcon,
  MonitorHeartOutlined as SystemIcon,
  ListAltOutlined as AuditIcon,
} from '@mui/icons-material';
import { hasPermission } from '../../utils/permissions';

/** Menu groups, in order; each section names one. */
export const ADMIN_GROUPS = ['People', 'Capabilities', 'Server'];

/** Admin sections in menu order; `permission` is the site permission that opens one, `group` its menu heading. */
export const ADMIN_SECTIONS = [
  { path: 'users', label: 'Users', group: 'People', Icon: UsersIcon, permission: 'users.view', Component: UsersPane },
  { path: 'roles', label: 'Roles', group: 'People', Icon: RolesIcon, permission: 'roles.manage', Component: RolesPane },
  { path: 'teams', label: 'Teams', group: 'People', Icon: TeamsIcon, permission: 'teams.manage', Component: TeamsPane },
  { path: 'invites', label: 'Invites', group: 'People', Icon: InvitesIcon, permission: 'invites.manage', Component: InvitesPane },
  { path: 'mcp', label: 'MCP servers', group: 'Capabilities', Icon: McpIcon, permission: 'mcp.manage', Component: McpServersPane },
  { path: 'skills', label: 'Skills', group: 'Capabilities', Icon: SkillsIcon, permission: 'skills.manage', Component: AdminSkillsPane },
  { path: 'settings', label: 'Settings', group: 'Server', Icon: SettingsIcon, permission: 'settings.manage', Component: EnvironmentPane },
  { path: 'system', label: 'System', group: 'Server', Icon: SystemIcon, permission: 'system.view', Component: SystemPane },
  { path: 'audit', label: 'Audit log', group: 'Server', Icon: AuditIcon, permission: 'audit.view', Component: AuditPane },
];

export const visibleSections = (user) => ADMIN_SECTIONS.filter((s) => hasPermission(user, s.permission));
