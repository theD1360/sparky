import React, { useState } from 'react';
import { Box, MenuItem, TextField, Typography } from '@mui/material';
import { announce } from '../chat/announce';
import { useAdminSettings, useUpdateAdminSettings } from '../../query/hooks/useTeams';
import { ActionMessage, LoadError, Loading, SectionCard, errorText } from './adminUi';

/** A settings row: label and helper text on the left, the control on the right (stacked on xs). */
export function SettingRow({ title, description, children, first, component, onSubmit }) {
  return (
    <Box
      component={component || 'div'}
      onSubmit={onSubmit}
      sx={{
        display: 'flex',
        flexDirection: { xs: 'column', sm: 'row' },
        alignItems: { xs: 'stretch', sm: 'center' },
        justifyContent: 'space-between',
        gap: { xs: 1.5, sm: 3 },
        px: 2.5,
        py: 2,
        borderTop: first ? 0 : 1,
        borderColor: 'border.default',
      }}
    >
      <Box sx={{ flex: '1 1 0', minWidth: 0 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 500 }}>{title}</Typography>
        {description ? <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 0.25 }}>{description}</Typography> : null}
      </Box>
      <Box sx={{ flex: 'none', display: 'flex', gap: 1.5, alignItems: 'center', width: { xs: '100%', sm: 'auto' } }}>{children}</Box>
    </Box>
  );
}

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
    <SectionCard title="Sign-up" description="Who can create an account and who can create teams." sx={{ mb: 3 }}>
      <Box sx={{ px: message ? 2.5 : 0 }}>
        <ActionMessage message={message} onClose={() => setMessage(null)} />
      </Box>
      {query.isError && !settings ? (
        <Box sx={{ px: 2.5, pb: 2.5 }}>
          <LoadError error={query.error} fallback="Failed to load sign-up settings" onRetry={() => query.refetch()} />
        </Box>
      ) : !settings ? (
        <Loading label="Loading sign-up settings" />
      ) : (
        <Box sx={{ borderTop: 1, borderColor: 'border.default' }}>
          <SettingRow
            first
            title="Registration"
            description={
              settings.registration_mode === 'invite'
                ? 'New accounts need an invitation link. The very first account is always allowed.'
                : 'Anyone who can reach the server can create an account.'
            }
          >
            <TextField
              select
              size="small"
              label="Registration"
              value={settings.registration_mode}
              disabled={update.isPending}
              onChange={(e) => save({ registration_mode: e.target.value }, 'Registration')}
              sx={{ minWidth: { sm: 240 }, flex: { xs: 1, sm: 'none' } }}
            >
              <MenuItem value="open">Open: anyone can sign up</MenuItem>
              <MenuItem value="invite">Invite only</MenuItem>
            </TextField>
          </SettingRow>
          <SettingRow
            title="Team creation"
            description={
              settings.team_creation === 'admins'
                ? 'Only people who can manage teams can create one.'
                : 'Every user can create teams and becomes their owner.'
            }
          >
            <TextField
              select
              size="small"
              label="Team creation"
              value={settings.team_creation}
              disabled={update.isPending}
              onChange={(e) => save({ team_creation: e.target.value }, 'Team creation')}
              sx={{ minWidth: { sm: 240 }, flex: { xs: 1, sm: 'none' } }}
            >
              <MenuItem value="everyone">Everyone</MenuItem>
              <MenuItem value="admins">Admins only</MenuItem>
            </TextField>
          </SettingRow>
        </Box>
      )}
    </SectionCard>
  );
}
