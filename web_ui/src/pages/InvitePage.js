import React, { useState } from 'react';
import { Link as RouterLink, useNavigate, useParams } from 'react-router-dom';
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material';
import { SparkMark } from '../components/common';
import { useAuth } from '../components/auth/AuthProvider';
import { useAcceptInvite, useInvitePreview } from '../query/hooks/useTeams';
import { errorText } from '../components/admin/adminUi';

const DEAD = {
  revoked: 'This invitation was revoked.',
  expired: 'This invitation has expired.',
  used_up: 'This invitation has already been used the maximum number of times.',
};

/** /invite/:token. Preview of an invitation; signed in you accept it, signed out you sign up or log in first. */
export default function InvitePage() {
  const { token } = useParams();
  const navigate = useNavigate();
  const { isAuthenticated, loading, user } = useAuth();
  const preview = useInvitePreview(token);
  const accept = useAcceptInvite();
  const [error, setError] = useState('');
  const [done, setDone] = useState(null);
  const here = `/invite/${token}`;

  const handleAccept = async () => {
    setError('');
    try {
      setDone(await accept.mutateAsync(token));
    } catch (e) {
      setError(errorText(e, 'Could not accept the invitation'));
    }
  };

  const data = preview.data;
  const dead = data && data.status !== 'active';
  const subject = data && data.team_name ? `join the team ${data.team_name}` : 'join this Sparky server';

  let body;
  if (preview.isLoading || loading) {
    body = <CircularProgress aria-label="Loading invitation" />;
  } else if (preview.isError) {
    body = (
      <Alert severity="error">
        {preview.error && preview.error.status === 404
          ? 'This invitation link is not valid. Check that you copied all of it.'
          : errorText(preview.error, 'Could not load the invitation')}
      </Alert>
    );
  } else if (dead) {
    body = <Alert severity="warning">{DEAD[data.status] || 'This invitation can no longer be used.'} Ask for a new one.</Alert>;
  } else if (done) {
    body = (
      <Box>
        <Alert severity="success" sx={{ mb: 2 }}>
          {done.joined
            ? `You joined ${done.team_name}.`
            : done.already_member
              ? `You are already in ${done.team_name}.`
              : 'This invitation is for new accounts, and you already have one.'}
        </Alert>
        <Button variant="contained" onClick={() => navigate('/chat')}>
          Go to chat
        </Button>
      </Box>
    );
  } else {
    body = (
      <Box>
        <Typography sx={{ fontSize: 16, mb: 2 }}>
          {data.invited_by ? `${data.invited_by} invited you to ${subject}.` : `You are invited to ${subject}.`}
        </Typography>
        {error ? (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        ) : null}
        {isAuthenticated ? (
          <Box>
            <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 2 }}>
              You are signed in as {user ? user.username : 'yourself'}.
            </Typography>
            <Button variant="contained" onClick={handleAccept} disabled={accept.isPending}>
              Accept invitation
            </Button>
          </Box>
        ) : (
          <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
            <Button variant="contained" component={RouterLink} to={`/register?invite=${encodeURIComponent(token)}`} state={{ from: here }}>
              Create an account
            </Button>
            <Button variant="outlined" component={RouterLink} to="/login" state={{ from: here }}>
              Log in
            </Button>
          </Box>
        )}
      </Box>
    );
  }

  return (
    <Box
      sx={{
        minHeight: '100vh',
        bgcolor: 'background.default',
        color: 'text.primary',
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        px: 3,
        py: 4,
        boxSizing: 'border-box',
      }}
    >
      <Box sx={{ width: '100%', maxWidth: 440 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 3 }}>
          <SparkMark size={32} />
          <Typography component="span" sx={{ fontWeight: 600, fontSize: 18, letterSpacing: '-0.01em' }}>
            Sparky
          </Typography>
        </Box>
        <Typography component="h1" sx={{ m: 0, mb: 3, fontSize: 22, fontWeight: 600 }}>
          Invitation
        </Typography>
        {body}
      </Box>
    </Box>
  );
}
