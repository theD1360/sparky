import React, { useEffect, useState } from 'react';
import { Box, Button, TextField, Typography } from '@mui/material';
import { announce } from '../chat/announce';
import { useAdminSettings, useUpdateAdminSettings } from '../../query/hooks/useTeams';
import { ActionMessage, LoadError, Loading, errorText, surfaceSx } from './adminUi';

export const MIN_RETENTION_DAYS = 30;
export const MAX_RETENTION_DAYS = 3650;

/** How long audit events are kept (server setting audit_retention_days; needs settings.manage). */
export default function AuditRetentionSetting() {
  const query = useAdminSettings();
  const update = useUpdateAdminSettings();
  const settings = query.data;
  const [days, setDays] = useState('');
  const [message, setMessage] = useState(null);

  useEffect(() => {
    if (settings && settings.audit_retention_days !== undefined) setDays(String(settings.audit_retention_days));
  }, [settings]);

  const value = Number(days);
  const valid = Number.isInteger(value) && value >= MIN_RETENTION_DAYS && value <= MAX_RETENTION_DAYS;
  const unchanged = settings && value === settings.audit_retention_days;

  const save = async (e) => {
    e.preventDefault();
    if (!valid) return;
    setMessage(null);
    try {
      await update.mutateAsync({ audit_retention_days: value });
      announce('Audit retention saved');
    } catch (err) {
      setMessage({ ok: false, text: errorText(err, 'Failed to save audit retention') });
    }
  };

  return (
    <Box component="section" aria-label="Audit log" sx={{ mb: 4 }}>
      <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600 }}>
        Audit log
      </Typography>
      <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1.5 }}>How long the record of admin and team changes is kept.</Typography>
      <ActionMessage message={message} onClose={() => setMessage(null)} />
      {query.isError && !settings ? (
        <LoadError error={query.error} fallback="Failed to load audit settings" onRetry={() => query.refetch()} />
      ) : !settings ? (
        <Loading label="Loading audit settings" />
      ) : (
        <Box component="form" onSubmit={save} sx={{ ...surfaceSx, p: 2.5, display: 'flex', gap: 1.5, alignItems: 'flex-start', flexWrap: 'wrap' }}>
          <TextField
            label="Keep audit events for (days)"
            type="number"
            value={days}
            onChange={(e) => setDays(e.target.value)}
            error={days !== '' && !valid}
            helperText={
              days !== '' && !valid
                ? `Enter ${MIN_RETENTION_DAYS} to ${MAX_RETENTION_DAYS} days.`
                : `At least ${MIN_RETENTION_DAYS} days. Older events are deleted automatically.`
            }
            slotProps={{ htmlInput: { min: MIN_RETENTION_DAYS, max: MAX_RETENTION_DAYS } }}
            sx={{ width: 280 }}
          />
          <Button type="submit" variant="contained" disabled={!valid || unchanged || update.isPending} sx={{ mt: 0.5 }}>
            Save retention
          </Button>
        </Box>
      )}
    </Box>
  );
}
