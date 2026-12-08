import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, FormControlLabel, IconButton, Switch, Tooltip, Typography } from '@mui/material';
import { ContentCopy as CopyIcon, Check as CheckIcon, Refresh as RefreshIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { copyText } from '../chat/clipboard';
import { announce } from '../chat/announce';
import { API_ORIGIN } from '../../config';
import { useOAuthApps, useDisconnectOAuthApp, useSetOAuthAppCanTeach } from '../../query/hooks/useOAuth';
import { relativeTime } from '../../utils/relativeTime';

/** The MCP endpoint external clients connect to. */
export const mcpEndpoint = () => `${API_ORIGIN || window.location.origin}/mcp`;

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString(undefined, { dateStyle: 'medium' });
}

/** A monospace line with a copy button. */
function CopyLine({ label, text }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const onCopy = async () => {
    if (await copyText(text)) {
      announce('Copied');
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <Box>
      <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 0.5 }}>{label}</Typography>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.5,
          pl: 1.5,
          pr: 0.5,
          border: 1,
          borderColor: 'border.default',
          borderRadius: '10px',
          bgcolor: 'surface.code',
        }}
      >
        <Box
          component="code"
          sx={{
            flex: 1,
            minWidth: 0,
            py: 1,
            fontFamily: 'fontFamilyMono',
            fontSize: 13,
            overflowWrap: 'anywhere',
          }}
        >
          {text}
        </Box>
        <Tooltip title={copied ? 'Copied' : 'Copy'}>
          <IconButton aria-label={`Copy ${label.toLowerCase()}`} onClick={onCopy}>
            {copied ? <CheckIcon fontSize="small" /> : <CopyIcon fontSize="small" />}
          </IconButton>
        </Tooltip>
      </Box>
    </Box>
  );
}

function EmptyState() {
  const endpoint = mcpEndpoint();
  return (
    <Box sx={{ py: 3, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box>
        <Typography sx={{ fontSize: 15, fontWeight: 500 }}>No apps connected</Typography>
        <Typography sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.5 }}>
          Apps such as Claude can use Sparky through its MCP server. Add this address as a remote MCP server in the
          app, then approve the connection when Sparky asks.
        </Typography>
      </Box>
      <CopyLine label="MCP endpoint" text={endpoint} />
      <CopyLine label="Claude Code command" text={`claude mcp add --transport http sparky ${endpoint}`} />
    </Box>
  );
}

/** Settings pane: apps connected to Sparky's MCP server, with a Disconnect action per app. */
function ConnectedAppsPane({ enabled = true }) {
  const query = useOAuthApps({ enabled });
  const disconnect = useDisconnectOAuthApp();
  const setCanTeach = useSetOAuthAppCanTeach();
  const [toDisconnect, setToDisconnect] = useState(null);
  const [toTeach, setToTeach] = useState(null);
  const [actionError, setActionError] = useState(null);

  const confirmDisconnect = async () => {
    const app = toDisconnect;
    if (!app) return;
    setToDisconnect(null);
    setActionError(null);
    try {
      await disconnect.mutateAsync({ clientId: app.client_id });
    } catch (error) {
      setActionError(error.message || `Could not disconnect ${app.client_name}.`);
    }
  };

  const changeCanTeach = async (app, canTeach) => {
    setActionError(null);
    try {
      await setCanTeach.mutateAsync({ clientId: app.client_id, canTeach });
    } catch (error) {
      setActionError(error.message || `Could not change ${app.client_name}.`);
    }
  };

  const confirmTeach = async () => {
    const app = toTeach;
    if (!app) return;
    setToTeach(null);
    await changeCanTeach(app, true);
  };

  // Turning learning on needs a confirmation; turning it off does not.
  const onToggleTeach = (app, checked) => {
    if (checked) setToTeach(app);
    else changeCanTeach(app, false);
  };

  const { apps } = query;

  return (
    <Box>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 1,
          pt: 1,
        }}
      >
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
          Apps you allowed to use Sparky. Disconnecting revokes their access.
        </Typography>
        <Button
          size="small"
          startIcon={<RefreshIcon />}
          onClick={() => query.refetch()}
          disabled={query.isFetching}
        >
          Refresh
        </Button>
      </Box>

      {actionError ? (
        <Alert severity="error" sx={{ mt: 2 }} onClose={() => setActionError(null)}>
          {actionError}
        </Alert>
      ) : null}

      {query.isLoading ? (
        <Box role="status" sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress size={32} aria-label="Loading connected apps" />
        </Box>
      ) : query.isError && !query.data ? (
        <Alert
          severity="error"
          sx={{ mt: 2 }}
          action={
            <Button color="inherit" size="small" onClick={() => query.refetch()} disabled={query.isFetching}>
              Retry
            </Button>
          }
        >
          {query.error?.message || 'Failed to load connected apps'}
        </Alert>
      ) : apps.length === 0 ? (
        <EmptyState />
      ) : (
        <Box component="ul" aria-label="Connected apps" sx={{ m: 0, mt: 1, p: 0, listStyle: 'none' }}>
          {apps.map((app) => {
            const connected = formatDate(app.created_at);
            const lastUsed = relativeTime(app.last_used_at);
            return (
              <Box
                component="li"
                key={app.client_id}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  gap: 1.5,
                  py: 1.5,
                  borderBottom: 1,
                  borderColor: 'border.default',
                }}
              >
                <Box sx={{ flex: '1 1 220px', minWidth: 0 }}>
                  <Typography sx={{ fontSize: 15, fontWeight: 500, lineHeight: 1.4, overflowWrap: 'anywhere' }}>
                    {app.client_name}
                  </Typography>
                  <Typography sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.45 }}>
                    {connected ? `Connected ${connected}` : 'Connected'}
                    {' · '}
                    {lastUsed ? `Last used ${lastUsed}` : 'Never used'}
                  </Typography>
                  {app.scopes && app.scopes.length > 0 ? (
                    <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, mt: 0.75 }} aria-label="Granted permissions">
                      {app.scopes.map((scope) => (
                        <Chip key={scope} size="small" label={scope} sx={{ fontFamily: 'fontFamilyMono', fontSize: 12 }} />
                      ))}
                    </Box>
                  ) : null}
                  <FormControlLabel
                    sx={{ mt: 0.5, ml: 0 }}
                    control={
                      <Switch
                        size="small"
                        checked={Boolean(app.can_teach)}
                        onChange={(event) => onToggleTeach(app, event.target.checked)}
                        slotProps={{ input: { 'aria-label': `Sparky learns from ${app.client_name}'s chats` } }}
                      />
                    }
                    label={<Typography sx={{ fontSize: 13 }}>Sparky learns from this app's chats</Typography>}
                  />
                </Box>
                <Button
                  variant="outlined"
                  color="error"
                  onClick={() => setToDisconnect(app)}
                  aria-label={`Disconnect ${app.client_name}`}
                >
                  Disconnect
                </Button>
              </Box>
            );
          })}
        </Box>
      )}

      <ConfirmDialog
        open={Boolean(toTeach)}
        title={toTeach ? `Let Sparky learn from ${toTeach.client_name}?` : 'Let Sparky learn?'}
        message="Chats sent by this app will count like your own: Sparky can update its memory of you and its own self-model from them. Only turn this on for an app you control."
        confirmLabel="Turn on"
        onClose={() => setToTeach(null)}
        onConfirm={confirmTeach}
      />

      <ConfirmDialog
        open={Boolean(toDisconnect)}
        title={toDisconnect ? `Disconnect ${toDisconnect.client_name}?` : 'Disconnect app?'}
        message="It loses access to Sparky right away. You can connect it again later and approve it again."
        confirmLabel="Disconnect"
        destructive
        onClose={() => setToDisconnect(null)}
        onConfirm={confirmDisconnect}
      />
    </Box>
  );
}

export default ConnectedAppsPane;
