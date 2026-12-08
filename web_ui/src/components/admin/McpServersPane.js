import React, { useState } from 'react';
import {
  Box,
  Button,
  Chip,
  IconButton,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Add as AddIcon,
  Delete as DeleteIcon,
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
import { ActionMessage, EmptyRow, LoadError, Loading, PaneHeader, errorText, tableSx } from './adminUi';

const NONE = [];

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
            <Button startIcon={<RefreshIcon />} onClick={handleReloadAll} disabled={reloadAll.isPending}>
              Reload tools
            </Button>
            <Button startIcon={<RefreshIcon />} onClick={() => query.refetch()} disabled={query.isFetching}>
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
        <TableContainer sx={tableSx}>
          <Table sx={{ minWidth: 720 }} aria-label="MCP servers">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Transport</TableCell>
                <TableCell>Target</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {servers.length === 0 ? (
                <EmptyRow colSpan={5}>No MCP servers configured. Add a stdio or remote server to get started.</EmptyRow>
              ) : (
                servers.map((server) => (
                  <TableRow key={server.name}>
                    <TableCell>
                      <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{server.name}</Typography>
                      {server.description ? (
                        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{server.description}</Typography>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={server.url ? server.transport || server.type || 'http' : 'stdio'}
                        size="small"
                        variant="outlined"
                      />
                    </TableCell>
                    <TableCell>
                      <Typography sx={{ fontFamily: (t) => t.typography.fontFamilyMono, fontSize: 13, overflowWrap: 'anywhere' }}>
                        {server.url ? server.url : `${server.command || ''} ${(server.args || []).join(' ')}`.trim()}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={server.disabled ? 'Disabled' : 'Enabled'}
                        size="small"
                        variant="outlined"
                        color={server.disabled ? 'default' : 'success'}
                      />
                    </TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                      <Switch
                        checked={!server.disabled}
                        onChange={() => handleToggle(server)}
                        inputProps={{ 'aria-label': `${server.disabled ? 'Enable' : 'Disable'} ${server.name}` }}
                      />
                      <Tooltip title="Edit">
                        <IconButton
                          aria-label={`Edit ${server.name}`}
                          onClick={() => setDialog({ open: true, server })}
                        >
                          <EditIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Reload toolchains">
                        <IconButton
                          aria-label={`Reload toolchains for ${server.name}`}
                          onClick={() => handleReloadServer(server.name)}
                        >
                          <RefreshIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Delete">
                        <IconButton aria-label={`Delete ${server.name}`} color="error" onClick={() => setToDelete(server)}>
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Box
        component="ul"
        sx={{ mt: 3, mb: 0, pl: 2.5, fontSize: 13, color: 'text.muted', display: 'flex', flexDirection: 'column', gap: 0.5 }}
      >
        <li>Add local stdio servers (command and args) or remote HTTP, SSE or streamable HTTP servers.</li>
        <li>Changes are written to mcp.json and active chat toolchains are reloaded.</li>
        <li>Disable a server to keep its config without exposing its tools to the agent.</li>
      </Box>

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
