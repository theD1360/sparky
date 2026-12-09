import React, { useState } from 'react';
import { Box, Button, ButtonBase, IconButton, InputAdornment, TextField, Tooltip, Typography } from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon, Search as SearchIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminTeams, useCreateTeam, useDeleteTeam } from '../../query/hooks/useTeams';
import TeamDetail from '../teams/TeamDetail';
import { ActionMessage, LoadError, Loading, PaneHeader, errorText, surfaceSx } from './adminUi';

/** Admin → Teams: every team on the server (needs teams.manage), with create, delete and a detail view. */
export default function TeamsPane() {
  const query = useAdminTeams();
  const create = useCreateTeam();
  const remove = useDeleteTeam();
  const [openId, setOpenId] = useState(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);
  const [search, setSearch] = useState('');

  const handleCreate = async () => {
    setMessage(null);
    try {
      const team = await create.mutateAsync({ name: name.trim() });
      announce(`${team.name} created`);
      setCreating(false);
      setName('');
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to create team') });
    }
  };

  const handleDelete = async () => {
    const team = toDelete;
    if (!team) return;
    setMessage(null);
    try {
      await remove.mutateAsync(team.id);
      announce(`${team.name} deleted`);
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to delete team') });
    }
    setToDelete(null);
  };

  if (openId) return <TeamDetail teamId={openId} onBack={() => setOpenId(null)} onGone={() => setOpenId(null)} />;

  return (
    <Box>
      <PaneHeader
        title="Teams"
        description="Every team on this server. You can manage any team here, whether or not you are a member."
        actions={
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setCreating(true)}>
            Create team
          </Button>
        }
      />
      <ActionMessage message={message} onClose={() => setMessage(null)} />
      {creating ? (
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2, alignItems: 'flex-start' }}>
          <TextField size="small" label="Team name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <Button variant="contained" onClick={handleCreate} disabled={!name.trim() || create.isPending}>
            Create
          </Button>
          <Button variant="outlined" onClick={() => setCreating(false)}>
            Cancel
          </Button>
        </Box>
      ) : null}
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load teams" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading teams" />
      ) : (
        <>
          <TextField
            size="small"
            label="Search teams"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            sx={{ mb: 2, width: '100%', maxWidth: 360 }}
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
          <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 1.5 }}>
            {query.teams
              .filter((t) => !search.trim() || t.name.toLowerCase().includes(search.trim().toLowerCase()))
              .map((team) => (
                <Box key={team.id} sx={{ ...surfaceSx, p: 2.25, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
                  <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start' }}>
                    <Box
                      aria-hidden="true"
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '10px',
                        flex: 'none',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontWeight: 600,
                        color: 'primary.main',
                        bgcolor: 'surface.selected',
                      }}
                    >
                      {(team.name.trim()[0] || '?').toUpperCase()}
                    </Box>
                    <Box sx={{ minWidth: 0, flex: 1 }}>
                      <Typography sx={{ fontSize: 15, fontWeight: 600 }} noWrap>
                        {team.name}
                      </Typography>
                      <Typography sx={{ fontSize: 13, color: 'text.muted' }} noWrap>
                        {team.description || 'No description'}
                      </Typography>
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mt: 'auto' }}>
                    <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
                      {team.member_count} {team.member_count === 1 ? 'member' : 'members'}
                    </Typography>
                    <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>
                      <Button size="small" variant="outlined" aria-label={`Open ${team.name}`} onClick={() => setOpenId(team.id)}>
                        Open
                      </Button>
                      <Tooltip title="Delete">
                        <IconButton aria-label={`Delete ${team.name}`} color="error" onClick={() => setToDelete(team)}>
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </Box>
                  </Box>
                </Box>
              ))}
            <ButtonBase
              aria-label="Create a new team"
              onClick={() => setCreating(true)}
              sx={{
                border: '1px dashed',
                borderColor: 'border.default',
                borderRadius: '14px',
                minHeight: 120,
                flexDirection: 'column',
                gap: 0.5,
                color: 'text.muted',
                '&:hover': { bgcolor: 'surface.hover', color: 'primary.main' },
              }}
            >
              <AddIcon />
              <Typography sx={{ fontSize: 14, fontWeight: 500, color: 'inherit' }}>Create team</Typography>
            </ButtonBase>
          </Box>
          {query.teams.length === 0 ? (
            <Typography sx={{ fontSize: 14, color: 'text.muted', mt: 2 }}>No teams yet.</Typography>
          ) : null}
        </>
      )}
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : ''}
        message="The team, its members and its invitations are removed. This can't be undone."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}
