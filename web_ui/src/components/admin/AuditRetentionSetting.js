import React, { useEffect, useState } from 'react';
import { Box, Button, TextField } from '@mui/material';
import { announce } from '../chat/announce';
import { useAdminSettings, useUpdateAdminSettings } from '../../query/hooks/useTeams';
import { ActionMessage, LoadError, Loading, SectionCard, errorText } from './adminUi';
import { SettingRow } from './SignUpSettings';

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
    <SectionCard title="Audit log" description="How long the record of admin and team changes is kept." sx={{ mb: 3 }}>
      <Box sx={{ px: message ? 2.5 : 0 }}>
        <ActionMessage message={message} onClose={() => setMessage(null)} />
      </Box>
      {query.isError && !settings ? (
        <Box sx={{ px: 2.5, pb: 2.5 }}>
          <LoadError error={query.error} fallback="Failed to load audit settings" onRetry={() => query.refetch()} />
        </Box>
      ) : !settings ? (
        <Loading label="Loading audit settings" />
      ) : (
        <Box sx={{ borderTop: 1, borderColor: 'border.default' }}>
          <SettingRow
            first
            component="form"
            onSubmit={save}
            title="Retention period"
            description={
              days !== '' && !valid
                ? `Enter ${MIN_RETENTION_DAYS} to ${MAX_RETENTION_DAYS} days.`
                : `At least ${MIN_RETENTION_DAYS} days. Older events are deleted automatically.`
            }
          >
            <TextField
              size="small"
              label="Keep audit events for (days)"
              type="number"
              value={days}
              onChange={(e) => setDays(e.target.value)}
              error={days !== '' && !valid}
              slotProps={{ htmlInput: { min: MIN_RETENTION_DAYS, max: MAX_RETENTION_DAYS } }}
              sx={{ width: { xs: 'auto', sm: 240 }, flex: { xs: 1, sm: 'none' } }}
            />
            <Button type="submit" variant="contained" disabled={!valid || unchanged || update.isPending}>
              Save retention
            </Button>
          </SettingRow>
        </Box>
      )}
    </SectionCard>
  );
}
