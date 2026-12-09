import React, { useState } from 'react';
import { Alert, Box, Button, CircularProgress, Tooltip, Typography } from '@mui/material';
import { Add as AddIcon, Refresh as RefreshIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAuth } from '../auth/AuthProvider';
import {
  useUserMcpServers,
  useDeleteUserMcpServer,
  useReloadUserMcp,
} from '../../query/hooks/useUserMcpServers';
import ServerRow from './ServerRow';
import BuiltinTools from './BuiltinTools';
import ServerDialog from './ServerDialog';

function GroupHeading({ children, action }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pt: 3, pb: 0.5, minHeight: 40 }}>
      <Typography component="h3" sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted' }}>
        {children}
      </Typography>
      {action}
    </Box>
  );
}

const AddButton = (props) => (
  <Button size="small" startIcon={<AddIcon />} {...props}>
    Add server
  </Button>
);

/** Settings → Tools: built-in tools, system servers and the user's own MCP servers. */
export default function ToolsPane({ enabled = true }) {
  const { user } = useAuth();
  const mcp = useUserMcpServers({ enabled });
  const deleteMcp = useDeleteUserMcpServer();
  const reloadMcp = useReloadUserMcp();
  const [dialog, setDialog] = useState({ open: false, server: null });
  const [toRemove, setToRemove] = useState(null);
  const [reloadResult, setReloadResult] = useState(null); // { ok, text }
  const [removeError, setRemoveError] = useState('');

  const handleReload = async () => {
    setReloadResult(null);
    try {
      const result = await reloadMcp.mutateAsync();
      const n = result && typeof result.tools_loaded === 'number' ? result.tools_loaded : null;
      const text = n === null ? 'Reloaded' : `Reloaded · ${n} ${n === 1 ? 'tool' : 'tools'}`;
      setReloadResult({ ok: true, text });
      announce(text);
    } catch (e) {
      const text = e.detail || e.message || 'Failed to reload tools';
      setReloadResult({ ok: false, text });
      announce(text);
    }
  };

  const handleConfirmRemove = async () => {
    const server = toRemove;
    if (!server) return;
    setRemoveError('');
    try {
      await deleteMcp.mutateAsync({ name: server.name });
    } catch (e) {
      setRemoveError(e.detail || e.message || 'Failed to delete server');
    }
    setToRemove(null);
  };

  const openAdd = () => setDialog({ open: true, server: null });
  const busy = reloadMcp.isPending || deleteMcp.isPending;

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, pt: 1 }}>
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Servers that give Sparky extra tools.</Typography>
        <Tooltip title="Reconnect to every server and reload its tools">
          <span>
            <Button
              size="small"
              variant="outlined"
              startIcon={reloadMcp.isPending ? <CircularProgress size={16} /> : <RefreshIcon />}
              disabled={busy || !user?.id}
              onClick={handleReload}
            >
              Reload
            </Button>
          </span>
        </Tooltip>
      </Box>
      <Box aria-live="polite">
        {reloadResult ? (
          <Typography sx={{ fontSize: 13, pt: 1, color: reloadResult.ok ? 'success.main' : 'error.main' }}>
            {reloadResult.text}
          </Typography>
        ) : null}
      </Box>

      {!user?.id ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 3 }}>Sign in to manage MCP servers.</Typography>
      ) : mcp.isError && !mcp.data ? (
        <Alert severity="error" sx={{ mt: 2 }} action={<Button color="inherit" size="small" onClick={() => mcp.refetch()}>Retry</Button>}>
          {mcp.error?.message || 'Failed to load MCP servers'}
        </Alert>
      ) : mcp.isLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress size={32} aria-label="Loading servers" />
        </Box>
      ) : (
        <>
          {mcp.builtinTools.length > 0 ? (
            <>
              <GroupHeading>Built into Sparky</GroupHeading>
              <BuiltinTools tools={mcp.builtinTools} />
            </>
          ) : null}

          <GroupHeading>System servers</GroupHeading>
          {mcp.system.length === 0 ? (
            <Typography sx={{ fontSize: 14, color: 'text.muted', py: 1.5 }}>No system servers configured</Typography>
          ) : (
            mcp.system.map((server) => <ServerRow key={server.name} server={server} system />)
          )}

          {mcp.team.length > 0 ? (
            <>
              <GroupHeading>Team servers</GroupHeading>
              {mcp.team.map((server) => (
                <ServerRow
                  key={server.name}
                  server={{ ...server, name: server.display_name || server.name }}
                  team={server.team_name}
                />
              ))}
            </>
          ) : null}

          <GroupHeading action={mcp.extra.length > 0 ? <AddButton onClick={openAdd} /> : null}>Your servers</GroupHeading>
          {removeError ? (
            <Alert severity="error" onClose={() => setRemoveError('')} sx={{ mb: 1 }}>
              {removeError}
            </Alert>
          ) : null}
          {mcp.extra.length === 0 ? (
            <Box sx={{ py: 1.5 }}>
              <Typography sx={{ fontSize: 14, color: 'text.muted', pb: 1 }}>No personal servers yet.</Typography>
              <AddButton variant="outlined" onClick={openAdd} />
            </Box>
          ) : (
            mcp.extra.map((server) => (
              <ServerRow
                key={server.name}
                server={server}
                disabled={busy}
                onEdit={(s) => setDialog({ open: true, server: s })}
                onRemove={setToRemove}
              />
            ))
          )}
        </>
      )}

      <ServerDialog open={dialog.open} server={dialog.server} onClose={() => setDialog((d) => ({ ...d, open: false }))} />

      <ConfirmDialog
        open={Boolean(toRemove)}
        title={toRemove ? `Remove ${toRemove.name}?` : 'Remove server?'}
        message="Sparky stops using this MCP server and its tools. You can add it again later."
        confirmLabel="Remove"
        destructive
        busy={deleteMcp.isPending}
        onClose={() => setToRemove(null)}
        onConfirm={handleConfirmRemove}
      />
    </Box>
  );
}
