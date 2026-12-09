import React, { useState } from 'react';
import { Alert, Box, Button, InputAdornment, TextField, Typography } from '@mui/material';
import { Add as AddIcon, LinkOutlined as LinkIcon } from '@mui/icons-material';
import { announce } from '../chat/announce';
import { useAcceptInvite, useCreateTeam, useMyTeams, useRemoveTeamMember } from '../../query/hooks/useTeams';
import { ConfirmDialog } from '../common';
import { useAuth } from '../auth/AuthProvider';
import { errorText, LoadError, Loading, Pill, surfaceSx } from '../admin/adminUi';
import TeamDetail from '../teams/TeamDetail';

/** The token of a pasted invitation link (or a bare token): the last path segment, without query or hash. */
const inviteToken = (value) => {
  const clean = String(value || '').trim().split(/[?#]/)[0].replace(/\/+$/, '');
  return clean.split('/').pop() || '';
};

function SubHeading({ children }) {
  return (
    <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600, color: 'text.muted', mb: 1 }}>
      {children}
    </Typography>
  );
}

/** Settings → Teams: the teams you belong to, with a detail view for members and invitations. */
export default function TeamsPane({ enabled = true, onOpenDocuments }) {
  const query = useMyTeams({ enabled });
  const create = useCreateTeam();
  const accept = useAcceptInvite();
  const removeMember = useRemoveTeamMember();
  const { user } = useAuth();
  const [openId, setOpenId] = useState(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  const [link, setLink] = useState('');
  const [leaving, setLeaving] = useState(null);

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

  const handleJoin = async (e) => {
    e.preventDefault();
    const token = inviteToken(link);
    if (!token) return;
    setError('');
    try {
      const result = await accept.mutateAsync(token);
      announce(`Joined ${(result && result.team_name) || 'the team'}`);
      setLink('');
    } catch (err) {
      setError(errorText(err, 'Could not join with that invitation link'));
    }
  };

  const handleLeave = async () => {
    const team = leaving;
    setError('');
    try {
      await removeMember.mutateAsync({ teamId: team.id, userId: user.id });
      announce(`Left ${team.name}`);
    } catch (e) {
      setError(errorText(e, 'Failed to leave team'));
    }
    setLeaving(null);
  };

  if (openId) return <TeamDetail teamId={openId} onBack={() => setOpenId(null)} onGone={() => setOpenId(null)} onOpenDocuments={onOpenDocuments} />;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3, pt: 1 }}>
      <Box sx={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 1.5, flexWrap: 'wrap' }}>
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
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap' }}>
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
        <Alert severity="error" onClose={() => setError('')}>
          {error}
        </Alert>
      ) : null}
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load teams" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading teams" />
      ) : query.teams.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted' }}>You are not in a team yet.</Typography>
      ) : (
        <Box component="ul" aria-label="Your teams" sx={{ ...surfaceSx, listStyle: 'none', m: 0, p: 0, overflow: 'hidden', '& > li + li': { borderTop: 1, borderColor: 'border.default' } }}>
          {query.teams.map((t) => (
            <Box component="li" key={t.id} sx={{ display: 'flex', alignItems: 'center', gap: 1.75, px: 2.25, py: 1.75, flexWrap: 'wrap' }}>
              <Box
                aria-hidden="true"
                sx={{ flex: '0 0 40px', height: 40, borderRadius: '12px', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, bgcolor: 'surface.selected', color: 'primary.main' }}
              >
                {(t.name || '?').charAt(0).toUpperCase()}
              </Box>
              <Box onClick={() => setOpenId(t.id)} sx={{ flex: '1 1 200px', minWidth: 0, cursor: 'pointer' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  <Typography sx={{ fontWeight: 600, fontSize: 15 }}>{t.name}</Typography>
                  <Pill tone="accent">{t.my_role ? t.my_role.name : 'member'}</Pill>
                </Box>
                <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{`${t.member_count} ${t.member_count === 1 ? 'member' : 'members'}`}</Typography>
              </Box>
              <Box sx={{ display: 'flex', gap: 1 }}>
                <Button size="small" variant="outlined" onClick={() => setOpenId(t.id)} aria-label={`Open ${t.name}`} sx={{ borderRadius: 999 }}>
                  Open
                </Button>
                {t.my_role ? (
                  <Button size="small" variant="outlined" color="error" onClick={() => setLeaving(t)} aria-label={`Leave ${t.name}`} sx={{ borderRadius: 999 }}>
                    Leave
                  </Button>
                ) : null}
              </Box>
            </Box>
          ))}
        </Box>
      )}

      <Box component="section">
        <SubHeading>Join with an invite link</SubHeading>
        <Box component="form" onSubmit={handleJoin} sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          <TextField
            size="small"
            value={link}
            onChange={(e) => setLink(e.target.value)}
            placeholder="Paste an invitation link"
            inputProps={{ 'aria-label': 'Invitation link' }}
            sx={{ flex: '1 1 260px' }}
            InputProps={{ startAdornment: <InputAdornment position="start"><LinkIcon fontSize="small" sx={{ color: 'text.muted' }} /></InputAdornment> }}
          />
          <Button type="submit" variant="outlined" disabled={!inviteToken(link) || accept.isPending}>
            Join
          </Button>
        </Box>
      </Box>

      <ConfirmDialog
        open={Boolean(leaving)}
        title={leaving ? `Leave ${leaving.name}?` : 'Leave team?'}
        message="You lose access to the team until someone adds you again."
        confirmLabel="Leave"
        destructive
        busy={removeMember.isPending}
        onConfirm={handleLeave}
        onClose={() => setLeaving(null)}
      />
    </Box>
  );
}
