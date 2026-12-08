import React, { useState } from 'react';
import {
  Box,
  Button,
  Chip,
  IconButton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon, Edit as EditIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminPermissions, useAdminRoles, useDeleteAdminRole } from '../../query/hooks/useAdminRoles';
import RoleDialog from './RoleDialog';
import { ActionMessage, EmptyRow, LoadError, Loading, PaneHeader, errorText, tableSx } from './adminUi';

const GROUPS = [
  { scope: 'site', title: 'Site roles', description: 'Given to users; they apply across the whole server.' },
  { scope: 'team', title: 'Team roles', description: 'Given to members inside a team.' },
];

/** Why a role cannot be deleted, or '' when it can. */
export function deleteBlocker(role) {
  if (role.builtin) return 'Built-in roles cannot be deleted';
  if (role.scope === 'site' && role.user_count > 0) {
    return `Held by ${role.user_count} ${role.user_count === 1 ? 'user' : 'users'}. Remove it from them first.`;
  }
  return '';
}

/** Admin → Roles: site and team roles and what each may do (needs roles.manage). */
export default function RolesPane() {
  const roles = useAdminRoles();
  const permissions = useAdminPermissions();
  const remove = useDeleteAdminRole();
  const [dialog, setDialog] = useState({ open: false, role: null });
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);

  const handleDelete = async () => {
    const role = toDelete;
    if (!role) return;
    setMessage(null);
    try {
      await remove.mutateAsync(role.id);
      announce(`${role.name} deleted`);
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to delete role') });
    }
    setToDelete(null);
  };

  const failed = roles.isError && roles.data === undefined;
  const catalogReady = permissions.items.length > 0;

  return (
    <Box>
      <PaneHeader
        title="Roles"
        description="A role is a named set of permissions. A user's permissions are the union of their roles'."
        actions={
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => setDialog({ open: true, role: null })}
            disabled={!catalogReady}
          >
            Create role
          </Button>
        }
      />
      <ActionMessage message={message} onClose={() => setMessage(null)} />

      {failed ? (
        <LoadError error={roles.error} fallback="Failed to load roles" onRetry={() => roles.refetch()} />
      ) : roles.isLoading ? (
        <Loading label="Loading roles" />
      ) : (
        GROUPS.map((group) => {
          const items = roles.items.filter((r) => r.scope === group.scope);
          return (
            <Box key={group.scope} component="section" aria-label={group.title} sx={{ mb: 4 }}>
              <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600 }}>
                {group.title}
              </Typography>
              <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1.5 }}>{group.description}</Typography>
              <TableContainer sx={tableSx}>
                <Table sx={{ minWidth: 640 }} aria-label={group.title}>
                  <TableHead>
                    <TableRow>
                      <TableCell>Role</TableCell>
                      <TableCell>Permissions</TableCell>
                      <TableCell>Members</TableCell>
                      <TableCell align="right">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {items.length === 0 ? (
                      <EmptyRow colSpan={4}>No {group.scope} roles yet.</EmptyRow>
                    ) : (
                      items.map((role) => {
                        const blocker = deleteBlocker(role);
                        return (
                          <TableRow key={role.id}>
                            <TableCell sx={{ maxWidth: 360 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                                <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{role.name}</Typography>
                                {role.builtin ? <Chip label="Built-in" size="small" variant="outlined" /> : null}
                              </Box>
                              {role.description ? (
                                <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{role.description}</Typography>
                              ) : null}
                            </TableCell>
                            <TableCell>
                              {role.permissions.length === 0 ? (
                                <Typography sx={{ fontSize: 13, color: 'text.muted' }}>None</Typography>
                              ) : (
                                <Typography sx={{ fontSize: 13 }}>
                                  {role.permissions.length} {role.permissions.length === 1 ? 'permission' : 'permissions'}
                                </Typography>
                              )}
                            </TableCell>
                            <TableCell>{role.scope === 'site' ? role.user_count : '-'}</TableCell>
                            <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                              <Tooltip title="Edit">
                                <IconButton aria-label={`Edit ${role.name}`} onClick={() => setDialog({ open: true, role })}>
                                  <EditIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title={blocker || 'Delete'}>
                                <span>
                                  <IconButton
                                    aria-label={`Delete ${role.name}`}
                                    color="error"
                                    disabled={Boolean(blocker)}
                                    onClick={() => setToDelete(role)}
                                  >
                                    <DeleteIcon fontSize="small" />
                                  </IconButton>
                                </span>
                              </Tooltip>
                            </TableCell>
                          </TableRow>
                        );
                      })
                    )}
                  </TableBody>
                </Table>
              </TableContainer>
            </Box>
          );
        })
      )}

      <RoleDialog
        open={dialog.open}
        role={dialog.role}
        catalog={permissions.items}
        onClose={() => setDialog({ open: false, role: null })}
        onSaved={(saved, isEdit) => {
          setDialog({ open: false, role: null });
          announce(`${saved ? saved.name : 'Role'} ${isEdit ? 'saved' : 'created'}`);
        }}
      />
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : ''}
        message="The role is removed. This can't be undone."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}
