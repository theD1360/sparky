import React, { useMemo, useState } from 'react';
import {
  Box,
  Button,
  Chip,
  IconButton,
  InputAdornment,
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
  Search as SearchIcon,
} from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminUsers, useDeleteAdminUser, useSaveAdminUser } from '../../query/hooks/useAdmin';
import { useAdminRoles } from '../../query/hooks/useAdminRoles';
import { usePermissions } from '../auth/usePermissions';
import UserDialog from './UserDialog';
import { ActionMessage, EmptyRow, LoadError, Loading, PaneHeader, errorText, tableSx } from './adminUi';

const NONE = [];

/**
 * Admin → Users. users.view lists them read-only; users.manage adds create, edit, role changes,
 * deactivate and delete. Role choices come from the roles API, which users.view may read.
 */
export default function UsersPane() {
  const { can } = usePermissions();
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
  const columns = canManage ? 6 : 5;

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

      <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', mb: 2 }}>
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

      {users.isError && users.data === undefined ? (
        <LoadError error={users.error} fallback="Failed to load users" onRetry={() => users.refetch()} />
      ) : users.isLoading ? (
        <Loading label="Loading users" />
      ) : (
        <TableContainer sx={tableSx}>
          <Table sx={{ minWidth: 700 }} aria-label="Users">
            <TableHead>
              <TableRow>
                <TableCell>Username</TableCell>
                <TableCell>Email</TableCell>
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
                    <TableCell>{user.username}</TableCell>
                    <TableCell sx={{ overflowWrap: 'anywhere' }}>{user.email}</TableCell>
                    <TableCell>
                      <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                        {(user.roles || []).length === 0 ? (
                          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>None</Typography>
                        ) : (
                          user.roles.map((role) => <Chip key={role} label={role} size="small" variant="outlined" />)
                        )}
                      </Box>
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={user.is_active ? 'Active' : 'Inactive'}
                        size="small"
                        variant="outlined"
                        color={user.is_active ? 'success' : 'default'}
                      />
                    </TableCell>
                    <TableCell>{new Date(user.created_at).toLocaleDateString()}</TableCell>
                    {canManage ? (
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                        <Tooltip title="Edit">
                          <IconButton aria-label={`Edit ${user.username}`} onClick={() => setDialog({ open: true, user })}>
                            <EditIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        {user.is_active ? (
                          <Tooltip title="Deactivate">
                            <IconButton
                              aria-label={`Deactivate ${user.username}`}
                              onClick={() => setPending({ kind: 'deactivate', user })}
                            >
                              <DeactivateIcon fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        ) : (
                          <Tooltip title="Activate">
                            <IconButton aria-label={`Activate ${user.username}`} onClick={() => activate(user)}>
                              <ActivateIcon fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        )}
                        <Tooltip title="Delete">
                          <IconButton
                            aria-label={`Delete ${user.username}`}
                            color="error"
                            onClick={() => setPending({ kind: 'delete', user })}
                          >
                            <DeleteIcon fontSize="small" />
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
      )}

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
