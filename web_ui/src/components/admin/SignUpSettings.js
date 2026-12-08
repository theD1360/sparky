import React, { useState } from 'react';
import { Box, MenuItem, TextField, Typography } from '@mui/material';
import { announce } from '../chat/announce';
import { useAdminSettings, useUpdateAdminSettings } from '../../query/hooks/useTeams';
import { ActionMessage, LoadError, Loading, errorText, surfaceSx } from './adminUi';

/** Sign-up controls (registration mode and who may create teams), shown in the Settings section. */
export default function SignUpSettings() {
  const query = useAdminSettings();
  const update = useUpdateAdminSettings();
  const [message, setMessage] = useState(null);
  const settings = query.data;

  const save = async (body, what) => {
    setMessage(null);
    try {
      await update.mutateAsync(body);
      announce(`${what} saved`);
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to save settings') });
    }
  };

  return (
    <Box component="section" aria-label="Sign-up" sx={{ mb: 4 }}>
      <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600 }}>
        Sign-up
      </Typography>
      <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1.5 }}>Who can create an account and who can create teams.</Typography>
      <ActionMessage message={message} onClose={() => setMessage(null)} />
      {query.isError && !settings ? (
        <LoadError error={query.error} fallback="Failed to load sign-up settings" onRetry={() => query.refetch()} />
      ) : !settings ? (
        <Loading label="Loading sign-up settings" />
      ) : (
        <Box sx={{ ...surfaceSx, p: 2.5, display: 'flex', flexDirection: 'column', gap: 2.5 }}>
          <TextField
            select
            label="Registration"
            value={settings.registration_mode}
            disabled={update.isPending}
            onChange={(e) => save({ registration_mode: e.target.value }, 'Registration')}
            helperText={
              settings.registration_mode === 'invite'
                ? 'New accounts need an invitation link. The very first account is always allowed.'
                : 'Anyone who can reach the server can create an account.'
            }
          >
            <MenuItem value="open">Open: anyone can sign up</MenuItem>
            <MenuItem value="invite">Invite only</MenuItem>
          </TextField>
          <TextField
            select
            label="Team creation"
            value={settings.team_creation}
            disabled={update.isPending}
            onChange={(e) => save({ team_creation: e.target.value }, 'Team creation')}
            helperText={
              settings.team_creation === 'admins'
                ? 'Only people who can manage teams can create one.'
                : 'Every user can create teams and becomes their owner.'
            }
          >
            <MenuItem value="everyone">Everyone</MenuItem>
            <MenuItem value="admins">Admins only</MenuItem>
          </TextField>
        </Box>
      )}
    </Box>
  );
}
