import React, { useState } from 'react';
import { Box, Button, IconButton, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon, Edit as EditIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminPermissions, useAdminRoles, useDeleteAdminRole } from '../../query/hooks/useAdminRoles';
import RoleDialog from './RoleDialog';
import { ActionMessage, LoadError, Loading, PaneHeader, Pill, errorText, surfaceSx } from './adminUi';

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
  const [scope, setScope] = useState('site');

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
        <>
          <ToggleButtonGroup
            exclusive
            size="small"
            value={scope}
            onChange={(_, v) => v && setScope(v)}
            aria-label="Role scope"
            sx={{ mb: 2 }}
          >
            {GROUPS.map((g) => (
              <ToggleButton key={g.scope} value={g.scope} sx={{ textTransform: 'none', px: 2 }}>
                {g.title} ({roles.items.filter((r) => r.scope === g.scope).length})
              </ToggleButton>
            ))}
          </ToggleButtonGroup>
          {(() => {
            const group = GROUPS.find((g) => g.scope === scope);
            const items = roles.items.filter((r) => r.scope === scope);
            return (
              <Box component="section" aria-label={group.title}>
                <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1.5 }}>{group.description}</Typography>
                {items.length === 0 ? (
                  <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>No {scope} roles yet.</Typography>
                ) : (
                  <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(2, minmax(0, 1fr))' }, gap: 1.5 }}>
                    {items.map((role) => {
                      const blocker = deleteBlocker(role);
                      const count = role.permissions.length;
                      return (
                        <Box key={role.id} sx={{ ...surfaceSx, p: 2.25, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
                          <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
                            <Box sx={{ flex: 1, minWidth: 0 }}>
                              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                                <Typography sx={{ fontSize: 15, fontWeight: 600 }}>{role.name}</Typography>
                                {role.builtin ? <Pill>Built-in</Pill> : null}
                              </Box>
                              <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 0.5 }}>
                                {role.description || 'No description'}
                              </Typography>
                            </Box>
                            <Box sx={{ display: 'flex', flex: 'none' }}>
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
                            </Box>
                          </Box>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                            <Typography sx={{ fontSize: 13, mr: 0.5 }}>
                              {count === 0 ? 'No permissions' : `${count} ${count === 1 ? 'permission' : 'permissions'}`}
                            </Typography>
                            {role.permissions.slice(0, 4).map((p) => (
                              <Box
                                key={p}
                                component="span"
                                sx={{
                                  fontFamily: 'monospace',
                                  fontSize: 11.5,
                                  px: 0.875,
                                  py: 0.25,
                                  borderRadius: '6px',
                                  bgcolor: 'surface.selected',
                                  color: 'text.secondary',
                                }}
                              >
                                {p}
                              </Box>
                            ))}
                            {count > 4 ? (
                              <Typography component="span" sx={{ fontSize: 12, color: 'text.muted' }}>
                                +{count - 4} more
                              </Typography>
                            ) : null}
                          </Box>
                          {role.scope === 'site' ? (
                            <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
                              {role.user_count} {role.user_count === 1 ? 'member' : 'members'}
                            </Typography>
                          ) : null}
                        </Box>
                      );
                    })}
                  </Box>
                )}
              </Box>
            );
          })()}
        </>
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
