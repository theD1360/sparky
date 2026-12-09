import React, { useState } from 'react';
import {
  Box,
  Button,
  IconButton,
  MenuItem,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { ExpandLess as ExpandLessIcon, ExpandMore as ExpandMoreIcon } from '@mui/icons-material';
import { EmptyRow, LoadError, Loading, NameAvatar, Pill, surfaceSx, tableHeadSx, tableSx, toolbarSx } from './adminUi';

/** Readable labels of the recorded actions; an unknown action falls back to its own words. */
export const ACTION_LABELS = {
  'user.create': 'Created a user',
  'user.register': 'Signed up',
  'user.update': 'Updated a user',
  'user.activate': 'Activated a user',
  'user.deactivate': 'Deactivated a user',
  'user.delete': 'Deleted a user',
  'user.roles.set': "Set a user's roles",
  'user.roles.add': 'Gave a user a role',
  'user.roles.remove': 'Took a role from a user',
  'role.create': 'Created a role',
  'role.update': 'Changed a role',
  'role.delete': 'Deleted a role',
  'team.create': 'Created a team',
  'team.rename': 'Renamed a team',
  'team.update': 'Changed a team',
  'team.delete': 'Deleted a team',
  'team.member.add': 'Added a team member',
  'team.member.role': "Changed a member's team role",
  'team.member.remove': 'Removed a team member',
  'team.member.leave': 'Left a team',
  'invite.create': 'Created an invitation',
  'invite.revoke': 'Revoked an invitation',
  'invite.redeem': 'Used an invitation',
  'settings.update': 'Changed server settings',
  'env.update': 'Changed an environment variable',
  'mcp.server.create': 'Added an MCP server',
  'mcp.server.update': 'Changed an MCP server',
  'mcp.server.delete': 'Removed an MCP server',
  'skill.create': 'Added a server skill',
  'skill.update': 'Changed a server skill',
  'skill.enable': 'Turned a skill on for everyone',
  'skill.disable': 'Turned a skill off for everyone',
  'skill.delete': 'Deleted a server skill',
  'team.skill.create': 'Added a team skill',
  'team.skill.update': 'Changed a team skill',
  'team.skill.enable': 'Turned a team skill on',
  'team.skill.disable': 'Turned a team skill off',
  'team.skill.delete': 'Deleted a team skill',
  'team.mcp.create': 'Added a team MCP server',
  'team.mcp.update': 'Changed a team MCP server',
  'team.mcp.delete': 'Removed a team MCP server',
  'team.collection.create': 'Created a team collection',
  'team.collection.rename': 'Renamed a team collection',
  'team.collection.delete': 'Deleted a team collection',
  'team.document.create': 'Added a team document',
  'team.document.move': 'Moved a team document',
  'team.document.delete': 'Deleted a team document',
  'team.knowledge.create': 'Added team knowledge',
  'team.knowledge.update': 'Changed team knowledge',
  'team.knowledge.delete': 'Deleted team knowledge',
  'auth.login': 'Signed in',
  'auth.login.failed': 'Failed sign-in',
  'auth.logout': 'Signed out',
  'auth.password_reset.request': 'Asked for a password reset',
  'auth.password_reset': 'Reset a password',
  'audit.export': 'Exported the audit log',
};

export const actionLabel = (action) => {
  if (ACTION_LABELS[action]) return ACTION_LABELS[action];
  const words = String(action || '').replace(/[._]/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'Unknown action';
};

/** The action groups of the filter (the server matches the prefix). */
export const ACTION_GROUPS = [
  { value: '', label: 'All actions' },
  { value: 'user.', label: 'Users' },
  { value: 'role.', label: 'Roles' },
  { value: 'team.', label: 'Teams and what they share' },
  { value: 'invite.', label: 'Invitations' },
  { value: 'settings.', label: 'Server settings' },
  { value: 'env.', label: 'Environment variables' },
  { value: 'mcp.', label: 'System MCP servers' },
  { value: 'skill.', label: 'Server skills' },
  { value: 'auth.', label: 'Sign-in and passwords' },
];

export const formatTime = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
};

/** Start (or end) of a local day as an ISO instant, for the from / to filters. */
export const dayBoundary = (value, end) => {
  if (!value) return '';
  const d = new Date(`${value}T${end ? '23:59:59.999' : '00:00:00'}`);
  return Number.isNaN(d.getTime()) ? '' : d.toISOString();
};

const mono = (t) => t.typography.fontFamilyMono;

const dayKey = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

/** "Today", "Yesterday" or the date, for the day header rows. */
export const dayLabel = (iso, now = new Date()) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso || '');
  const key = dayKey(iso);
  if (key === dayKey(now)) return 'Today';
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (key === dayKey(yesterday)) return 'Yesterday';
  return d.toLocaleDateString(undefined, { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' });
};

const ActionKey = ({ children }) => (
  <Box
    component="span"
    sx={{
      display: 'inline-block',
      px: 0.75,
      py: 0.125,
      borderRadius: '6px',
      bgcolor: 'surface.code',
      border: 1,
      borderColor: 'border.default',
      color: 'text.muted',
      fontFamily: mono,
      fontSize: 11.5,
    }}
  >
    {children}
  </Box>
);

/** `fields`: [{ name, label, type?: 'select', options?, width? }]. Applies on submit; `onChange(applied filters)`. */
export function FilterBar({ fields, onChange, actions }) {
  const empty = Object.fromEntries(fields.map((f) => [f.name, '']));
  const [draft, setDraft] = useState(empty);
  const apply = (e) => {
    if (e) e.preventDefault();
    onChange(draft);
  };
  const clear = () => {
    setDraft(empty);
    onChange(empty);
  };
  return (
    <Box
      component="form"
      role="search"
      aria-label="Filters"
      onSubmit={apply}
      sx={{ ...surfaceSx, ...toolbarSx, mb: 2, gap: 1, alignItems: 'center' }}
    >
      {fields.map((f) => (
        <TextField
          key={f.name}
          size="small"
          label={f.label}
          select={f.type === 'select'}
          type={f.type === 'date' ? 'date' : 'text'}
          value={draft[f.name]}
          onChange={(e) => setDraft({ ...draft, [f.name]: e.target.value })}
          slotProps={f.type === 'date' ? { inputLabel: { shrink: true } } : undefined}
          sx={{ minWidth: f.width || 170 }}
        >
          {f.type === 'select'
            ? f.options.map((o) => (
                <MenuItem key={o.value} value={o.value}>
                  {o.label}
                </MenuItem>
              ))
            : null}
        </TextField>
      ))}
      <Button type="submit" variant="contained" size="small">
        Apply filters
      </Button>
      <Button type="button" size="small" onClick={clear}>
        Clear
      </Button>
      {actions ? <Box sx={{ ml: 'auto' }}>{actions}</Box> : null}
    </Box>
  );
}

const Detail = ({ label, children }) =>
  children === null || children === undefined || children === '' ? null : (
    <Box sx={{ display: 'flex', gap: 1, fontSize: 13, py: 0.25 }}>
      <Typography component="span" sx={{ fontSize: 13, color: 'text.muted', minWidth: 90 }}>
        {label}
      </Typography>
      <Typography component="span" sx={{ fontSize: 13, overflowWrap: 'anywhere' }}>
        {children}
      </Typography>
    </Box>
  );

const Json = ({ value }) => (
  <Box
    component="pre"
    sx={{ m: 0, mt: 0.5, p: 1.5, fontFamily: mono, fontSize: 12, bgcolor: 'action.hover', borderRadius: 1, overflowX: 'auto' }}
  >
    {JSON.stringify(value, null, 2)}
  </Box>
);

/** A table of rows with an expandable details row. `columns`: [{ label, render(row) }]. */
function ExpandableTable({ label, rows, columns, details, empty, rowLabel }) {
  const [open, setOpen] = useState(() => new Set());
  const toggle = (id) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return (
    <TableContainer sx={tableSx}>
      <Table aria-label={label} size="small" sx={{ minWidth: 720, ...tableHeadSx }}>
        <TableHead>
          <TableRow>
            {columns.map((c) => (
              <TableCell key={c.label}>{c.label}</TableCell>
            ))}
            <TableCell align="right">Details</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.length === 0 ? (
            <EmptyRow colSpan={columns.length + 1}>{empty}</EmptyRow>
          ) : (
            rows.map((row, index) => {
              const expanded = open.has(row.id);
              const day = dayKey(row.at);
              const newDay = day !== '' && (index === 0 || day !== dayKey(rows[index - 1].at));
              return (
                <React.Fragment key={row.id}>
                  {newDay ? (
                    <TableRow>
                      <TableCell
                        colSpan={columns.length + 1}
                        sx={{ py: 0.75, bgcolor: 'surface.code', fontSize: 12, fontWeight: 600, color: 'text.muted' }}
                      >
                        {dayLabel(row.at)}
                      </TableCell>
                    </TableRow>
                  ) : null}
                  <TableRow hover>
                    {columns.map((c) => (
                      <TableCell key={c.label} sx={{ verticalAlign: 'top' }}>
                        {c.render(row)}
                      </TableCell>
                    ))}
                    <TableCell align="right" sx={{ verticalAlign: 'top' }}>
                      <IconButton
                        size="small"
                        aria-label={`${expanded ? 'Hide' : 'Show'} details of ${rowLabel(row)}`}
                        aria-expanded={expanded}
                        onClick={() => toggle(row.id)}
                      >
                        {expanded ? <ExpandLessIcon fontSize="small" /> : <ExpandMoreIcon fontSize="small" />}
                      </IconButton>
                    </TableCell>
                  </TableRow>
                  {expanded ? (
                    <TableRow>
                      <TableCell colSpan={columns.length + 1} sx={{ bgcolor: 'surface.code' }}>
                        {details(row)}
                      </TableCell>
                    </TableRow>
                  ) : null}
                </React.Fragment>
              );
            })
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

const targetText = (e) => [e.target_type, e.target_name || e.target_id].filter(Boolean).join(': ');

/** Admin / team events: when, who, what, target; details expand. `showTeam` adds the team id to the details. */
export function EventsTable({ events, label = 'Audit events', empty = 'No matching activity.' }) {
  return (
    <ExpandableTable
      label={label}
      rows={events}
      empty={empty}
      rowLabel={(e) => `${actionLabel(e.action)} at ${formatTime(e.at)}`}
      columns={[
        { label: 'When', render: (e) => <Typography sx={{ fontSize: 13, whiteSpace: 'nowrap' }}>{formatTime(e.at)}</Typography> },
        {
          label: 'Who',
          render: (e) => (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
              <NameAvatar name={e.actor_name || '?'} size={26} />
              <Typography sx={{ fontSize: 14 }}>
                {e.actor_name || (e.actor_id ? 'Deleted user' : 'System or signed out')}
              </Typography>
            </Box>
          ),
        },
        {
          label: 'What',
          render: (e) => (
            <>
              <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{actionLabel(e.action)}</Typography>
              <ActionKey>{e.action}</ActionKey>
            </>
          ),
        },
        { label: 'Target', render: (e) => <Typography sx={{ fontSize: 14, overflowWrap: 'anywhere' }}>{targetText(e)}</Typography> },
      ]}
      details={(e) => (
        <Box>
          <Detail label="Actor id">{e.actor_id}</Detail>
          <Detail label="Target id">{e.target_id}</Detail>
          <Detail label="Team id">{e.team_id}</Detail>
          <Detail label="IP address">{e.ip}</Detail>
          {e.details && Object.keys(e.details).length ? <Json value={e.details} /> : <Detail label="Details">None recorded.</Detail>}
        </Box>
      )}
    />
  );
}

/** Calls MCP clients made: when, who, tool, result; arguments (already redacted by the server) expand. */
export function McpCallsTable({ calls }) {
  return (
    <ExpandableTable
      label="MCP app calls"
      rows={calls}
      empty="No matching calls."
      rowLabel={(c) => `${c.tool} at ${formatTime(c.at)}`}
      columns={[
        { label: 'When', render: (c) => <Typography sx={{ fontSize: 13, whiteSpace: 'nowrap' }}>{formatTime(c.at)}</Typography> },
        { label: 'User', render: (c) => <Typography sx={{ fontSize: 14 }}>{c.user_name || c.user_id || 'Unknown'}</Typography> },
        { label: 'Tool', render: (c) => <Typography sx={{ fontSize: 14, fontFamily: mono }}>{c.tool}</Typography> },
        {
          label: 'Result',
          render: (c) => <Pill tone={c.ok ? 'success' : 'danger'}>{c.ok ? 'OK' : 'Failed'}</Pill>,
        },
        {
          label: 'Time',
          render: (c) => <Typography sx={{ fontSize: 13 }}>{c.duration_ms == null ? '' : `${c.duration_ms} ms`}</Typography>,
        },
      ]}
      details={(c) => (
        <Box>
          <Detail label="Client">{c.client_id}</Detail>
          <Detail label="Scope">{c.scope}</Detail>
          <Detail label="Chat">{c.chat_id}</Detail>
          <Detail label="Error">{c.error}</Detail>
          {c.args && Object.keys(c.args).length ? <Json value={c.args} /> : <Detail label="Arguments">None recorded.</Detail>}
        </Box>
      )}
    />
  );
}

/** The paged list around a table: loading, error with retry, the table, and "Load more". */
export function PagedList({ query, loadingLabel, errorFallback, children }) {
  if (query.isError && query.data === undefined) {
    return <LoadError error={query.error} fallback={errorFallback} onRetry={() => query.refetch()} />;
  }
  if (query.isLoading) return <Loading label={loadingLabel} />;
  return (
    <Box>
      {children}
      {query.hasNextPage ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', mt: 2 }}>
          <Button variant="outlined" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage ? 'Loading…' : 'Load more'}
          </Button>
        </Box>
      ) : null}
      {query.isError && query.data !== undefined ? (
        <LoadError error={query.error} fallback={errorFallback} onRetry={() => query.fetchNextPage()} />
      ) : null}
    </Box>
  );
}
