import React, { useState } from 'react';
import {
  Box,
  Button,
  IconButton,
  Switch,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Add as AddIcon,
  Delete as DeleteIcon,
  Dns as DnsIcon,
  Edit as EditIcon,
  Refresh as RefreshIcon,
} from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import {
  useAdminMcpServers,
  useDeleteAdminMcpServer,
  useReloadAdminMcp,
  useReloadAdminServer,
  useToggleAdminMcpServer,
} from '../../query/hooks/useAdmin';
import McpServerDialog from './McpServerDialog';
import { ActionMessage, EmptyState, LoadError, Loading, PaneHeader, Pill, SectionCard, errorText, surfaceSx, toolbarSx } from './adminUi';

const NONE = [];
const target = (server) =>
  server.url ? server.url : `${server.command || ''} ${(server.args || []).join(' ')}`.trim();

/** Admin → MCP servers: the system catalog of tool servers (needs mcp.manage). */
export default function McpServersPane() {
  const query = useAdminMcpServers();
  const toggle = useToggleAdminMcpServer();
  const remove = useDeleteAdminMcpServer();
  const reloadAll = useReloadAdminMcp();
  const reloadOne = useReloadAdminServer();
  const [dialog, setDialog] = useState({ open: false, server: null });
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);

  const servers = query.data ? query.data.servers || NONE : NONE;
  const configPath = (query.data && query.data.config_path) || '';
  const fail = (e, fallback) => setMessage({ ok: false, text: errorText(e, fallback) });

  const handleReloadAll = async () => {
    setMessage(null);
    try {
      const data = await reloadAll.mutateAsync();
      setMessage({ ok: true, text: (data && data.message) || 'Tools reloaded' });
      announce('Tools reloaded');
    } catch (e) {
      fail(e, 'Failed to reload');
    }
  };

  const handleReloadServer = async (name) => {
    setMessage(null);
    try {
      const data = await reloadOne.mutateAsync(name);
      if (!data || !data.success) {
        setMessage({ ok: false, text: `Failed to reload server: ${(data && data.message) || 'unknown error'}` });
      } else {
        announce(`${name} reloaded`);
      }
    } catch (e) {
      fail(e, 'Error reloading server');
    }
  };

  const handleToggle = async (server) => {
    setMessage(null);
    try {
      await toggle.mutateAsync({ name: server.name, disabled: !server.disabled });
    } catch (e) {
      fail(e, 'Failed to update server');
    }
  };

  const handleDelete = async () => {
    const server = toDelete;
    if (!server) return;
    setMessage(null);
    try {
      await remove.mutateAsync(server.name);
      announce(`${server.name} deleted`);
    } catch (e) {
      fail(e, 'Failed to delete server');
    }
    setToDelete(null);
  };

  return (
    <Box>
      <PaneHeader
        title="MCP servers"
        description="The tool servers every user's agent can call. Changes are written to mcp.json and active chats reload their tools."
        actions={
          <>
            <Button variant="outlined" startIcon={<RefreshIcon />} onClick={handleReloadAll} disabled={reloadAll.isPending}>
              Reload tools
            </Button>
            <Button variant="outlined" startIcon={<RefreshIcon />} onClick={() => query.refetch()} disabled={query.isFetching}>
              Refresh
            </Button>
            <Button variant="contained" startIcon={<AddIcon />} onClick={() => setDialog({ open: true, server: null })}>
              Add server
            </Button>
          </>
        }
      />
      {configPath ? (
        <Typography
          sx={{ fontSize: 13, color: 'text.muted', fontFamily: (t) => t.typography.fontFamilyMono, overflowWrap: 'anywhere', mb: 2 }}
        >
          {configPath}
        </Typography>
      ) : null}
      <ActionMessage message={message} onClose={() => setMessage(null)} />

      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load MCP servers" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading MCP servers" />
      ) : (
        <Box sx={{ ...surfaceSx, overflow: 'hidden' }}>
          <Box sx={{ ...toolbarSx, justifyContent: 'space-between', borderBottom: servers.length ? 1 : 0, borderColor: 'border.default' }}>
            <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
              {servers.length} {servers.length === 1 ? 'server' : 'servers'} · {servers.filter((s) => !s.disabled).length} enabled
            </Typography>
          </Box>
          {servers.length === 0 ? (
            <EmptyState icon={DnsIcon} title="No MCP servers configured">
              Add a stdio or remote server to get started.
            </EmptyState>
          ) : (
            <Box component="ul" aria-label="MCP servers" sx={{ listStyle: 'none', m: 0, p: 0 }}>
              {servers.map((server, index) => (
                <Box
                  component="li"
                  key={server.name}
                  sx={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 2,
                    flexWrap: 'wrap',
                    px: 2.5,
                    py: 1.75,
                    borderTop: index > 0 ? 1 : 0,
                    borderColor: 'border.default',
                    '&:hover': { bgcolor: 'surface.hover' },
                  }}
                >
                  <Box sx={{ flex: '1 1 220px', minWidth: 0 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                      <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{server.name}</Typography>
                      <Pill tone={server.url ? 'info' : 'neutral'}>
                        {server.url ? server.transport || server.type || 'http' : 'stdio'}
                      </Pill>
                      {server.disabled ? <Pill>Disabled</Pill> : null}
                    </Box>
                    {server.description ? (
                      <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 0.25 }}>{server.description}</Typography>
                    ) : null}
                  </Box>
                  <Box
                    title={target(server)}
                    sx={{
                      flex: '1 1 260px',
                      minWidth: 0,
                      px: 1.25,
                      py: 0.75,
                      borderRadius: '8px',
                      border: 1,
                      borderColor: 'border.default',
                      bgcolor: 'surface.code',
                    }}
                  >
                    <Typography noWrap sx={{ fontFamily: (t) => t.typography.fontFamilyMono, fontSize: 12.5, color: 'text.secondary' }}>
                      {target(server)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', whiteSpace: 'nowrap', ml: 'auto' }}>
                    <Switch
                      checked={!server.disabled}
                      onChange={() => handleToggle(server)}
                      inputProps={{ 'aria-label': `${server.disabled ? 'Enable' : 'Disable'} ${server.name}` }}
                    />
                    <Tooltip title="Edit">
                      <IconButton aria-label={`Edit ${server.name}`} onClick={() => setDialog({ open: true, server })}>
                        <EditIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                    <Tooltip title="Reload toolchains">
                      <IconButton aria-label={`Reload toolchains for ${server.name}`} onClick={() => handleReloadServer(server.name)}>
                        <RefreshIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                    <Tooltip title="Delete">
                      <IconButton aria-label={`Delete ${server.name}`} color="error" onClick={() => setToDelete(server)}>
                        <DeleteIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </Box>
                </Box>
              ))}
            </Box>
          )}
        </Box>
      )}

      <SectionCard title="How servers run" sx={{ mt: 3, bgcolor: 'surface.code' }}>
        <Box
          component="ul"
          sx={{ mt: 0, mb: 0, px: 2.5, pb: 2.25, pl: 5, fontSize: 13, color: 'text.muted', display: 'flex', flexDirection: 'column', gap: 0.5 }}
        >
          <li>Add local stdio servers (command and args) or remote HTTP, SSE or streamable HTTP servers.</li>
          <li>Changes are written to mcp.json and active chat toolchains are reloaded.</li>
          <li>Disable a server to keep its config without exposing its tools to the agent.</li>
        </Box>
      </SectionCard>

      <McpServerDialog
        open={dialog.open}
        server={dialog.server}
        onClose={() => setDialog({ open: false, server: null })}
        onSaved={(name, isEdit) => {
          setDialog({ open: false, server: null });
          announce(`${name} ${isEdit ? 'saved' : 'added'}`);
        }}
      />
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : ''}
        message="Sparky removes this MCP server from its configuration and its tools stop being available to the agent. This can't be undone."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}
