import React, { useState } from 'react';
import { Alert, Box, Button, List, ListItemButton, ListItemText, TextField, Typography } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { announce } from '../chat/announce';
import { useCreateTeam, useMyTeams } from '../../query/hooks/useTeams';
import { errorText, LoadError, Loading } from '../admin/adminUi';
import TeamDetail from '../teams/TeamDetail';

/** Settings → Teams: the teams you belong to, with a detail view for members and invitations. */
export default function TeamsPane({ enabled = true, onOpenDocuments }) {
  const query = useMyTeams({ enabled });
  const create = useCreateTeam();
  const [openId, setOpenId] = useState(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [error, setError] = useState('');

  const handleCreate = async () => {
    setError('');
    try {
      const team = await create.mutateAsync({ name: name.trim() });
      announce(`${team.name} created`);
      setCreating(false);
      setName('');
      setOpenId(team.id);
    } catch (e) {
      setError(errorText(e, 'Failed to create team'));
    }
  };

  if (openId) return <TeamDetail teamId={openId} onBack={() => setOpenId(null)} onGone={() => setOpenId(null)} onOpenDocuments={onOpenDocuments} />;

  return (
    <Box sx={{ pt: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, flexWrap: 'wrap', mb: 1 }}>
        <Box>
          <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600 }}>
            Your teams
          </Typography>
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Groups of people who work together in Sparky.</Typography>
        </Box>
        {!creating ? (
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setCreating(true)}>
            Create team
          </Button>
        ) : null}
      </Box>
      {creating ? (
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap', my: 2 }}>
          <TextField size="small" label="Team name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          <Button variant="contained" onClick={handleCreate} disabled={!name.trim() || create.isPending}>
            Create
          </Button>
          <Button variant="outlined" onClick={() => { setCreating(false); setError(''); }}>
            Cancel
          </Button>
        </Box>
      ) : null}
      {error ? (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>
          {error}
        </Alert>
      ) : null}
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load teams" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading teams" />
      ) : query.teams.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 3 }}>You are not in a team yet.</Typography>
      ) : (
        <List aria-label="Your teams" disablePadding>
          {query.teams.map((t) => (
            <ListItemButton key={t.id} onClick={() => setOpenId(t.id)} sx={{ borderRadius: '10px' }}>
              <ListItemText
                primary={t.name}
                secondary={`${t.my_role ? t.my_role.name : 'member'} · ${t.member_count} ${t.member_count === 1 ? 'member' : 'members'}`}
              />
            </ListItemButton>
          ))}
        </List>
      )}
    </Box>
  );
}
