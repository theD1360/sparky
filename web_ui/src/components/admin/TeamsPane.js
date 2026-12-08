import React, { useState } from 'react';
import {
  Box,
  Button,
  IconButton,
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
import { Add as AddIcon, Delete as DeleteIcon, OpenInNew as OpenIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminTeams, useCreateTeam, useDeleteTeam } from '../../query/hooks/useTeams';
import TeamDetail from '../teams/TeamDetail';
import { ActionMessage, EmptyRow, LoadError, Loading, PaneHeader, errorText, tableSx } from './adminUi';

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
        <TableContainer sx={tableSx}>
          <Table sx={{ minWidth: 560 }} aria-label="Teams">
            <TableHead>
              <TableRow>
                <TableCell>Team</TableCell>
                <TableCell>Members</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {query.teams.length === 0 ? (
                <EmptyRow colSpan={3}>No teams yet.</EmptyRow>
              ) : (
                query.teams.map((team) => (
                  <TableRow key={team.id}>
                    <TableCell sx={{ maxWidth: 360 }}>
                      <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{team.name}</Typography>
                      {team.description ? <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{team.description}</Typography> : null}
                    </TableCell>
                    <TableCell>{team.member_count}</TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                      <Tooltip title="Open">
                        <IconButton aria-label={`Open ${team.name}`} onClick={() => setOpenId(team.id)}>
                          <OpenIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Delete">
                        <IconButton aria-label={`Delete ${team.name}`} color="error" onClick={() => setToDelete(team)}>
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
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
