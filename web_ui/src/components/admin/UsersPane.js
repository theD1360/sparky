import React, { useMemo, useState } from 'react';
import {
  Box,
  Button,
  IconButton,
  InputAdornment,
  ListItemIcon,
  ListItemText,
  Menu,
  MenuItem,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Add as AddIcon,
  Block as DeactivateIcon,
  CheckCircleOutline as ActivateIcon,
  Delete as DeleteIcon,
  Edit as EditIcon,
  MoreHoriz as MoreIcon,
  Search as SearchIcon,
} from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminUsers, useDeleteAdminUser, useSaveAdminUser } from '../../query/hooks/useAdmin';
import { useAdminRoles } from '../../query/hooks/useAdminRoles';
import { useAuth } from '../auth/AuthProvider';
import { usePermissions } from '../auth/usePermissions';
import UserDialog from './UserDialog';
import {
  ActionMessage,
  EmptyRow,
  LoadError,
  Loading,
  PaneHeader,
  PersonCell,
  Pill,
  StatCard,
  StatusDot,
  errorText,
  statGridSx,
  tableHeadSx,
  tableSx,
  toolbarSx,
} from './adminUi';

const NONE = [];

const shortDate = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
};

/**
 * Admin → Users. users.view lists them read-only; users.manage adds create, edit, role changes,
 * deactivate and delete. Role choices come from the roles API, which users.view may read.
 */
export default function UsersPane() {
  const { can } = usePermissions();
  const { user: me } = useAuth();
  const canManage = can('users.manage');
  const users = useAdminUsers();
  const roles = useAdminRoles();
  const saveUser = useSaveAdminUser();
  const remove = useDeleteAdminUser();
  const [dialog, setDialog] = useState({ open: false, user: null });
  const [pending, setPending] = useState(null); // { kind: 'delete' | 'deactivate', user }
  const [message, setMessage] = useState(null);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('all');
  const [roleFilter, setRoleFilter] = useState('all');
  const [menu, setMenu] = useState(null); // { anchor, user }

  const list = users.data || NONE;
  const roleOptions = useMemo(() => roles.items.filter((r) => r.scope === 'site').map((r) => r.name), [roles.items]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return list.filter(
      (u) =>
        (!q || u.username.toLowerCase().includes(q) || u.email.toLowerCase().includes(q)) &&
        (status === 'all' || (status === 'active' ? u.is_active : !u.is_active)) &&
        (roleFilter === 'all' || (u.roles || []).includes(roleFilter))
    );
  }, [list, search, status, roleFilter]);

  const run = async (action, fallback, done) => {
    setMessage(null);
    try {
      await action();
      if (done) announce(done);
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, fallback) });
    }
  };

  const confirm = async () => {
    const { kind, user } = pending;
    if (kind === 'delete') {
      await run(() => remove.mutateAsync(user.id), 'Failed to delete user', `${user.username} deleted`);
    } else {
      await run(
        () => saveUser.mutateAsync({ userId: user.id, body: { is_active: false } }),
        'Failed to deactivate user',
        `${user.username} deactivated`
      );
    }
    setPending(null);
  };

  const activate = (user) =>
    run(
      () => saveUser.mutateAsync({ userId: user.id, body: { is_active: true } }),
      'Failed to activate user',
      `${user.username} activated`
    );

  const filtering = search.trim() || status !== 'all' || roleFilter !== 'all';
  const columns = canManage ? 5 : 4;
  const activeCount = list.filter((u) => u.is_active).length;
  const adminCount = list.filter((u) => (u.roles || []).includes('admin')).length;

  return (
    <Box>
      <PaneHeader
        title="Users"
        description={
          canManage
            ? 'Everyone with an account on this server, their roles and whether they can sign in.'
            : 'Everyone with an account on this server. You can view users but not change them.'
        }
        actions={
          canManage ? (
            <Button startIcon={<AddIcon />} variant="contained" onClick={() => setDialog({ open: true, user: null })}>
              Create user
            </Button>
          ) : null
        }
      />
      <ActionMessage message={message} onClose={() => setMessage(null)} />

      {users.data !== undefined ? (
        <Box sx={{ ...statGridSx, mb: 2 }}>
          <StatCard label="Total users" value={list.length} />
          <StatCard label="Active" value={activeCount} />
          <StatCard label="Admins" value={adminCount} />
        </Box>
      ) : null}

      {users.isError && users.data === undefined ? (
        <LoadError error={users.error} fallback="Failed to load users" onRetry={() => users.refetch()} />
      ) : users.isLoading ? (
        <Loading label="Loading users" />
      ) : (
        <Box sx={{ ...tableSx, overflow: 'hidden' }}>
      <Box sx={toolbarSx}>
          <TextField
            size="small"
            label="Search users"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            sx={{ flex: '1 1 220px', maxWidth: 360 }}
            slotProps={{
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon fontSize="small" />
                  </InputAdornment>
                ),
              },
            }}
          />
          <TextField select size="small" label="Status" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ minWidth: 130 }}>
            <MenuItem value="all">All</MenuItem>
            <MenuItem value="active">Active</MenuItem>
            <MenuItem value="inactive">Inactive</MenuItem>
          </TextField>
          <TextField select size="small" label="Role" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} sx={{ minWidth: 140 }}>
            <MenuItem value="all">All</MenuItem>
            {roleOptions.map((r) => (
              <MenuItem key={r} value={r}>
                {r}
              </MenuItem>
            ))}
          </TextField>
        </Box>

        <TableContainer>
          <Table sx={{ minWidth: 640, ...tableHeadSx }} aria-label="Users">
            <TableHead>
              <TableRow>
                <TableCell>User</TableCell>
                <TableCell>Roles</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Created</TableCell>
                {canManage ? <TableCell align="right">Actions</TableCell> : null}
              </TableRow>
            </TableHead>
            <TableBody>
              {filtered.length === 0 ? (
                <EmptyRow colSpan={columns}>{filtering ? 'No users match these filters.' : 'No users found.'}</EmptyRow>
              ) : (
                filtered.map((user) => (
                  <TableRow key={user.id}>
                    <TableCell>
                      <PersonCell name={user.username} detail={user.email} suffix={me && me.id === user.id ? 'you' : null} />
                    </TableCell>
                    <TableCell>
                      <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                        {(user.roles || []).length === 0 ? (
                          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>None</Typography>
                        ) : (
                          user.roles.map((role) => (
                            <Pill key={role} tone={role === 'admin' ? 'accent' : 'neutral'}>
                              {role}
                            </Pill>
                          ))
                        )}
                      </Box>
                    </TableCell>
                    <TableCell>
                      <StatusDot tone={user.is_active ? 'success' : 'neutral'}>{user.is_active ? 'Active' : 'Inactive'}</StatusDot>
                    </TableCell>
                    <TableCell>{shortDate(user.created_at)}</TableCell>
                    {canManage ? (
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                        <Tooltip title="Edit">
                          <IconButton aria-label={`Edit ${user.username}`} onClick={() => setDialog({ open: true, user })}>
                            <EditIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip title="More actions">
                          <IconButton aria-label={`More actions for ${user.username}`} onClick={(e) => setMenu({ anchor: e.currentTarget, user })}>
                            <MoreIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
          <Box sx={{ px: 2, py: 1.5, borderTop: 1, borderColor: 'border.default', fontSize: 13, color: 'text.muted' }}>
            Showing {filtered.length} of {list.length} users
          </Box>
        </Box>
      )}

      <Menu anchorEl={menu && menu.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        {menu && menu.user.is_active ? (
          <MenuItem
            onClick={() => {
              setPending({ kind: 'deactivate', user: menu.user });
              setMenu(null);
            }}
          >
            <ListItemIcon>
              <DeactivateIcon fontSize="small" />
            </ListItemIcon>
            <ListItemText>Deactivate</ListItemText>
          </MenuItem>
        ) : menu ? (
          <MenuItem
            onClick={() => {
              activate(menu.user);
              setMenu(null);
            }}
          >
            <ListItemIcon>
              <ActivateIcon fontSize="small" />
            </ListItemIcon>
            <ListItemText>Activate</ListItemText>
          </MenuItem>
        ) : null}
        <MenuItem
          sx={{ color: 'error.main' }}
          onClick={() => {
            setPending({ kind: 'delete', user: menu.user });
            setMenu(null);
          }}
        >
          <ListItemIcon sx={{ color: 'inherit' }}>
            <DeleteIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>Delete</ListItemText>
        </MenuItem>
      </Menu>

      {canManage ? (
        <UserDialog
          open={dialog.open}
          user={dialog.user}
          roleOptions={roleOptions}
          onClose={() => setDialog({ open: false, user: null })}
          onSaved={(name, isEdit) => {
            setDialog({ open: false, user: null });
            announce(`${name} ${isEdit ? 'saved' : 'created'}`);
          }}
        />
      ) : null}
      <ConfirmDialog
        open={Boolean(pending)}
        title={pending ? `${pending.kind === 'delete' ? 'Delete' : 'Deactivate'} ${pending.user.username}?` : ''}
        message={
          pending && pending.kind === 'delete'
            ? "This account is removed and the user can no longer sign in. This can't be undone."
            : 'The user can no longer sign in until you activate the account again. Their data is kept.'
        }
        confirmLabel={pending && pending.kind === 'delete' ? 'Delete' : 'Deactivate'}
        destructive
        busy={remove.isPending || saveUser.isPending}
        onConfirm={confirm}
        onClose={() => setPending(null)}
      />
    </Box>
  );
}
