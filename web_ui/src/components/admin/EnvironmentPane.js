import React, { useState } from 'react';
import { Alert, Box, IconButton, TextField, Typography } from '@mui/material';
import { Check as CheckIcon, Close as CloseIcon, Edit as EditIcon } from '@mui/icons-material';
import { announce } from '../chat/announce';
import { useAdminEnv, useUpdateAdminEnvVar } from '../../query/hooks/useAdmin';
import SignUpSettings from './SignUpSettings';
import AuditRetentionSetting from './AuditRetentionSetting';
import { ActionMessage, LoadError, Loading, PaneHeader, errorText, surfaceSx } from './adminUi';

const NONE = [];
const monoInput = { input: { sx: { fontFamily: (theme) => theme.typography.fontFamilyMono } } };
const mono = (t) => t.typography.fontFamilyMono;

/** Admin → Environment variables: the documented settings, editable for the running process (needs settings.manage). */
export default function EnvironmentPane() {
  const query = useAdminEnv();
  const update = useUpdateAdminEnvVar();
  const [editingKey, setEditingKey] = useState(null);
  const [editValue, setEditValue] = useState('');
  const [message, setMessage] = useState(null);
  const vars = query.data || NONE;

  const commit = async (key) => {
    const value = editValue;
    setEditingKey(null);
    setMessage(null);
    try {
      await update.mutateAsync({ key, value });
      announce(`${key} updated`);
    } catch (e) {
      const text = errorText(e, 'Failed to update variable');
      setMessage({ ok: false, text: e.status === 401 || e.status === 403 ? text : `Failed to update ${key}: ${text}` });
    }
  };

  return (
    <Box>
      <PaneHeader title="Settings" description="Sign-up rules, how long the audit log is kept, and the server's environment variables." />
      <SignUpSettings />
      <AuditRetentionSetting />
      <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600 }}>
        Environment variables
      </Typography>
      <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1.5 }}>
        The documented server settings and their current values.
      </Typography>
      <Alert severity="info" sx={{ mb: 2 }}>
        Environment variables are loaded from .env files and the system environment. Changes here are runtime-only and
        do not persist on restart.
      </Alert>
      <ActionMessage message={message} onClose={() => setMessage(null)} />

      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load environment variables" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading environment variables" />
      ) : (
        <Box sx={surfaceSx}>
          {vars.length === 0 ? (
            <Typography sx={{ fontSize: 14, color: 'text.muted', textAlign: 'center', py: 4 }}>
              No environment variables loaded. Check the backend connection.
            </Typography>
          ) : (
            vars.map((envVar, index) => (
              <Box
                key={envVar.key}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 1,
                  px: 2.5,
                  py: 1.5,
                  borderTop: index > 0 ? 1 : 0,
                  borderColor: 'border.default',
                }}
              >
                <Box sx={{ minWidth: 0, flex: 1 }}>
                  <Typography sx={{ fontFamily: mono, fontSize: 14, fontWeight: 600, overflowWrap: 'anywhere' }}>
                    {envVar.key}
                  </Typography>
                  {envVar.description ? (
                    <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 0.5 }}>{envVar.description}</Typography>
                  ) : null}
                  {editingKey === envVar.key ? (
                    <TextField
                      size="small"
                      fullWidth
                      label="Value"
                      value={editValue}
                      onChange={(e) => setEditValue(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') commit(envVar.key);
                        else if (e.key === 'Escape') setEditingKey(null);
                      }}
                      autoFocus
                      slotProps={monoInput}
                      sx={{ mt: 1 }}
                    />
                  ) : (
                    <Typography sx={{ fontFamily: mono, fontSize: 13, overflowWrap: 'anywhere' }}>
                      {envVar.value}
                    </Typography>
                  )}
                </Box>
                <Box sx={{ display: 'flex', flex: 'none' }}>
                  {editingKey === envVar.key ? (
                    <>
                      <IconButton aria-label={`Save ${envVar.key}`} onClick={() => commit(envVar.key)}>
                        <CheckIcon fontSize="small" />
                      </IconButton>
                      <IconButton aria-label="Cancel editing" onClick={() => setEditingKey(null)}>
                        <CloseIcon fontSize="small" />
                      </IconButton>
                    </>
                  ) : (
                    <IconButton
                      aria-label={`Edit ${envVar.key}`}
                      onClick={() => {
                        setEditingKey(envVar.key);
                        setEditValue(envVar.value);
                      }}
                    >
                      <EditIcon fontSize="small" />
                    </IconButton>
                  )}
                </Box>
              </Box>
            ))
          )}
        </Box>
      )}
    </Box>
  );
}
