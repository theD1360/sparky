import React, { useState, useEffect } from 'react';
import { apiUrl } from '../config';
import {
  Box,
  Typography,
  Button,
  IconButton,
  TextField,
  Chip,
  Tabs,
  Tab,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Alert,
  CircularProgress,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Tooltip,
  MenuItem,
  useTheme,
} from '@mui/material';
import {
  Refresh as RefreshIcon,
  Edit as EditIcon,
  Add as AddIcon,
  Delete as DeleteIcon,
  Check as CheckIcon,
  Close as CloseIcon,
  ArrowBack as ArrowBackIcon,
} from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../components/auth/AuthProvider';
import { ConfirmDialog } from '../components/common';

/** Human-readable text for admin API failures; 401/403 get an explicit permission message. */
const adminErrorMessage = (status, fallback) =>
  status === 401 || status === 403
    ? 'Not authorised: sign in again with an administrator account.'
    : fallback;

function Admin() {
  const theme = useTheme();
  const mono = theme.typography.fontFamilyMono;
  const navigate = useNavigate();
  const { getAuthHeaders } = useAuth();
  const [currentTab, setCurrentTab] = useState(0);
  const [mcpServers, setMcpServers] = useState([]);
  const [mcpConfigPath, setMcpConfigPath] = useState('');
  const [envVars, setEnvVars] = useState([]);
  const [systemInfo, setSystemInfo] = useState(null);
  const [cacheStatus, setCacheStatus] = useState(null);
  const [loading, setLoading] = useState(false);
  const [envLoading, setEnvLoading] = useState(false);
  const [systemLoading, setSystemLoading] = useState(false);
  const [editingVar, setEditingVar] = useState(null);
  const [editValue, setEditValue] = useState('');
  const [showMcpDialog, setShowMcpDialog] = useState(false);
  const [editingMcpServer, setEditingMcpServer] = useState(null);
  const [mcpForm, setMcpForm] = useState({
    name: '',
    transportMode: 'stdio',
    command: 'python',
    argsText: '',
    url: '',
    type: 'sse',
    transport: '',
    bearerToken: '',
    description: '',
    // eslint-disable-next-line no-template-curly-in-string
    envText: 'PYTHONPATH=${PYTHONPATH:-/app/agent/src}',
    disabled: false,
  });
  
  // User management state
  const [users, setUsers] = useState([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [showUserDialog, setShowUserDialog] = useState(false);
  const [editingUser, setEditingUser] = useState(null);
  const [userForm, setUserForm] = useState({
    username: '',
    email: '',
    password: '',
    is_active: true,
    is_verified: false,
    roles: ['user'],
  });

  // Pending destructive action: { kind: 'server' | 'user', item }
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);
  // Add-role dialog: { user, value }
  const [roleDialog, setRoleDialog] = useState(null);

  // Load data on mount
  useEffect(() => {
    loadMcpServers();
    loadToolCacheStatus();
    loadEnvVars();
    loadSystemInfo();
    if (currentTab === 4) {
      loadUsers();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentTab]);

  const emptyMcpForm = () => ({
    name: '',
    transportMode: 'stdio',
    command: 'python',
    argsText: '',
    url: '',
    type: 'sse',
    transport: '',
    bearerToken: '',
    description: '',
    // eslint-disable-next-line no-template-curly-in-string
    envText: 'PYTHONPATH=${PYTHONPATH:-/app/agent/src}',
    disabled: false,
  });

  const serverToForm = (server) => {
    const isRemote = Boolean(server.url);
    const envText = server.env
      ? Object.entries(server.env).map(([k, v]) => `${k}=${v}`).join('\n')
      : '';
    return {
      name: server.name || '',
      transportMode: isRemote ? 'remote' : 'stdio',
      command: server.command || 'python',
      argsText: Array.isArray(server.args) ? server.args.join('\n') : '',
      url: server.url || '',
      type: server.type || 'sse',
      transport: server.transport || '',
      bearerToken: server.bearerToken || '',
      description: server.description || '',
      envText,
      disabled: Boolean(server.disabled),
    };
  };

  const parseEnvText = (text) => {
    const env = {};
    String(text || '')
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .forEach((line) => {
        const idx = line.indexOf('=');
        if (idx > 0) {
          env[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
        }
      });
    return Object.keys(env).length ? env : undefined;
  };

  const formToPayload = (form, { includeName = false } = {}) => {
    const payload = {
      description: form.description || undefined,
      disabled: Boolean(form.disabled),
      env: parseEnvText(form.envText),
    };
    if (includeName) {
      payload.name = form.name.trim();
    }
    if (form.transportMode === 'stdio') {
      payload.command = form.command.trim();
      payload.args = String(form.argsText || '')
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean);
    } else {
      payload.url = form.url.trim();
      if (form.transport) payload.transport = form.transport.trim();
      if (form.type) payload.type = form.type.trim();
      if (form.bearerToken && !String(form.bearerToken).startsWith('***')) {
        payload.bearerToken = form.bearerToken;
      } else if (form.bearerToken) {
        payload.bearerToken = form.bearerToken; // backend keeps existing if masked
      }
    }
    return payload;
  };

  const loadMcpServers = async () => {
    try {
      setLoading(true);
      const response = await fetch(apiUrl('/api/admin/mcp/servers'), {
        headers: getAuthHeaders(),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || `API returned ${response.status}`);
      }
      const data = await response.json();
      setMcpServers(data.servers || []);
      setMcpConfigPath(data.config_path || '');
    } catch (error) {
      console.error('Error loading MCP servers:', error);
      alert(`Failed to load MCP servers: ${error.message}`);
    } finally {
      setLoading(false);
    }
  };
  // Load users when tab is selected
  const loadUsers = async () => {
    try {
      setUsersLoading(true);
      const response = await fetch(apiUrl('/api/admin/users'), {
        headers: getAuthHeaders(),
      });
      if (response.ok) {
        const data = await response.json();
        setUsers(data);
      }
    } catch (error) {
      console.error('Error loading users:', error);
    } finally {
      setUsersLoading(false);
    }
  };
  
  const handleCreateUser = () => {
    setEditingUser(null);
    setUserForm({
      username: '',
      email: '',
      password: '',
      is_active: true,
      is_verified: false,
      roles: ['user'],
    });
    setShowUserDialog(true);
  };
  
  const handleEditUser = (user) => {
    setEditingUser(user);
    setUserForm({
      username: user.username,
      email: user.email,
      password: '',
      is_active: user.is_active,
      is_verified: user.is_verified,
      roles: user.roles || [],
    });
    setShowUserDialog(true);
  };
  
  const handleSaveUser = async () => {
    try {
      const url = editingUser 
        ? apiUrl(`/api/admin/users/${editingUser.id}`)
        : apiUrl('/api/admin/users');
      const method = editingUser ? 'PUT' : 'POST';
      
      const body = { ...userForm };
      if (!body.password && editingUser) {
        delete body.password; // Don't update password if empty
      }
      
      const response = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          ...getAuthHeaders(),
        },
        body: JSON.stringify(body),
      });
      
      if (response.ok) {
        setShowUserDialog(false);
        loadUsers();
      } else {
        const error = await response.json();
        alert(`Error: ${error.detail || 'Failed to save user'}`);
      }
    } catch (error) {
      console.error('Error saving user:', error);
      alert('Failed to save user');
    }
  };
  
  const handleDeleteUser = async (userId) => {
    try {
      const response = await fetch(apiUrl(`/api/admin/users/${userId}`), {
        method: 'DELETE',
        headers: getAuthHeaders(),
      });
      
      if (response.ok) {
        loadUsers();
      } else {
        const error = await response.json();
        alert(`Error: ${error.detail || 'Failed to delete user'}`);
      }
    } catch (error) {
      console.error('Error deleting user:', error);
      alert('Failed to delete user');
    }
  };
  
  const handleAssignRole = async (userId, role) => {
    try {
      const response = await fetch(apiUrl(`/api/admin/users/${userId}/roles`), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...getAuthHeaders(),
        },
        body: JSON.stringify({ role }),
      });
      
      if (response.ok) {
        loadUsers();
      } else {
        const error = await response.json();
        alert(`Error: ${error.detail || 'Failed to assign role'}`);
      }
    } catch (error) {
      console.error('Error assigning role:', error);
      alert('Failed to assign role');
    }
  };
  
  const handleRemoveRole = async (userId, role) => {
    try {
      const response = await fetch(apiUrl(`/api/admin/users/${userId}/roles/${role}`), {
        method: 'DELETE',
        headers: getAuthHeaders(),
      });
      
      if (response.ok) {
        loadUsers();
      } else {
        const error = await response.json();
        alert(`Error: ${error.detail || 'Failed to remove role'}`);
      }
    } catch (error) {
      console.error('Error removing role:', error);
      alert('Failed to remove role');
    }
  };

  const loadToolCacheStatus = async () => {
    try {
      const response = await fetch(apiUrl('/api/admin/tool_cache_status'), {
        headers: getAuthHeaders(),
      });
      const data = await response.json();
      setCacheStatus(data);
    } catch (error) {
      console.error('Error loading cache status:', error);
    }
  };

  const loadEnvVars = async () => {
    try {
      setEnvLoading(true);
      const response = await fetch(apiUrl('/api/admin/env'), { headers: getAuthHeaders() });
      const responseText = await response.text();

      if (!response.ok) {
        console.error('Env vars API error:', response.status, responseText);
        throw new Error(adminErrorMessage(response.status, `API returned ${response.status}`));
      }

      setEnvVars(JSON.parse(responseText));
    } catch (error) {
      console.error('Error loading env vars:', error);
      alert(`Failed to load environment variables: ${error.message}`);
    } finally {
      setEnvLoading(false);
    }
  };

  const loadSystemInfo = async () => {
    try {
      setSystemLoading(true);
      const response = await fetch(apiUrl('/api/admin/system'), { headers: getAuthHeaders() });
      
      if (!response.ok) {
        const errorText = await response.text();
        console.error('System info API error:', response.status, errorText);
        throw new Error(adminErrorMessage(response.status, `API returned ${response.status}: ${errorText}`));
      }
      
      const data = await response.json();
      setSystemInfo(data);
    } catch (error) {
      console.error('Error loading system info:', error);
      alert(`Failed to load system info: ${error.message}`);
    } finally {
      setSystemLoading(false);
    }
  };

  const handleRefreshServer = async (serverName) => {
    try {
      const response = await fetch(apiUrl(`/api/admin/servers/${serverName}/reload`), {
        method: 'POST',
        headers: getAuthHeaders(),
      });
      const data = await response.json();
      
      if (data.success) {
        await loadMcpServers();
        await loadToolCacheStatus();
      } else {
        alert(`Failed to reload server: ${data.message}`);
      }
    } catch (error) {
      console.error('Error reloading server:', error);
      alert(`Error reloading server: ${error.message}`);
    }
  };

  const handleOpenCreateMcp = () => {
    setEditingMcpServer(null);
    setMcpForm(emptyMcpForm());
    setShowMcpDialog(true);
  };

  const handleOpenEditMcp = (server) => {
    setEditingMcpServer(server);
    setMcpForm(serverToForm(server));
    setShowMcpDialog(true);
  };

  const handleSaveMcpServer = async () => {
    try {
      const isEdit = Boolean(editingMcpServer);
      const name = (isEdit ? editingMcpServer.name : mcpForm.name).trim();
      if (!name) {
        alert('Server name is required');
        return;
      }
      const payload = formToPayload(mcpForm, { includeName: !isEdit });
      const url = isEdit
        ? apiUrl(`/api/admin/mcp/servers/${encodeURIComponent(name)}`)
        : apiUrl('/api/admin/mcp/servers');
      const response = await fetch(url, {
        method: isEdit ? 'PUT' : 'POST',
        headers: {
          ...getAuthHeaders(),
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Save failed (${response.status})`);
      }
      setShowMcpDialog(false);
      await loadMcpServers();
      await loadToolCacheStatus();
    } catch (error) {
      console.error('Error saving MCP server:', error);
      alert(`Failed to save MCP server: ${error.message}`);
    }
  };

  const handleToggleMcpDisabled = async (server) => {
    try {
      const response = await fetch(
        apiUrl(`/api/admin/mcp/servers/${encodeURIComponent(server.name)}/disabled`),
        {
          method: 'PATCH',
          headers: {
            ...getAuthHeaders(),
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ disabled: !server.disabled }),
        }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Update failed (${response.status})`);
      }
      await loadMcpServers();
    } catch (error) {
      console.error('Error toggling MCP server:', error);
      alert(`Failed to update server: ${error.message}`);
    }
  };

  const handleDeleteMcpServer = async (server) => {
    try {
      const response = await fetch(
        apiUrl(`/api/admin/mcp/servers/${encodeURIComponent(server.name)}`),
        {
          method: 'DELETE',
          headers: getAuthHeaders(),
        }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Delete failed (${response.status})`);
      }
      await loadMcpServers();
      await loadToolCacheStatus();
    } catch (error) {
      console.error('Error deleting MCP server:', error);
      alert(`Failed to delete server: ${error.message}`);
    }
  };

  const handleReloadAllMcp = async () => {
    try {
      const response = await fetch(apiUrl('/api/admin/mcp/reload'), {
        method: 'POST',
        headers: getAuthHeaders(),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Reload failed (${response.status})`);
      }
      await loadMcpServers();
      await loadToolCacheStatus();
      alert(data.message || 'Tools reloaded');
    } catch (error) {
      console.error('Error reloading MCP toolchains:', error);
      alert(`Failed to reload: ${error.message}`);
    }
  };

  const handleUpdateEnvVar = async (key, value) => {
    try {
      const response = await fetch(apiUrl(`/api/admin/env/${key}`), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({ value }),
      });
      if (response.status === 401 || response.status === 403) {
        alert(adminErrorMessage(response.status, 'Failed to update variable'));
        return;
      }
      const data = await response.json();
      
      if (data.success) {
        await loadEnvVars(); // Reload to show updated value
      } else {
        alert(`Failed to update: ${data.message || data.detail || 'Unknown error'}`);
      }
    } catch (error) {
      console.error('Error updating env var:', error);
      alert(`Error updating variable: ${error.message}`);
    }
  };


  const handleConfirmDelete = async () => {
    if (!pendingDelete) return;
    setDeleting(true);
    try {
      if (pendingDelete.kind === 'server') {
        await handleDeleteMcpServer(pendingDelete.item);
      } else {
        await handleDeleteUser(pendingDelete.item.id);
      }
    } finally {
      setDeleting(false);
      setPendingDelete(null);
    }
  };

  const tableSx = {
    border: 1,
    borderColor: 'border.default',
    borderRadius: '14px',
    overflowX: 'auto',
    bgcolor: 'surface.paper',
  };
  const emptyCell = (colSpan, text) => (
    <TableRow>
      <TableCell colSpan={colSpan} align="center">
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>{text}</Typography>
      </TableCell>
    </TableRow>
  );
  const monoInput = { input: { sx: { fontFamily: mono } } };
  const spinner = (
    <Box sx={{ display: 'flex', justifyContent: 'center', py: 6 }}>
      <CircularProgress aria-label="Loading" />
    </Box>
  );
  const sectionHeader = (title, caption, actions) => (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: 1.5,
        mb: 2,
      }}
    >
      <Box sx={{ minWidth: 0 }}>
        <Typography component="h2" sx={{ fontSize: 18, fontWeight: 600 }}>
          {title}
        </Typography>
        {caption}
      </Box>
      {actions}
    </Box>
  );
  const statGrid = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 2 };
  const statCard = (label, value, detail) => (
    <Box
      sx={{
        border: 1,
        borderColor: 'border.default',
        borderRadius: '14px',
        bgcolor: 'surface.paper',
        p: 2.5,
      }}
    >
      <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{label}</Typography>
      <Typography sx={{ fontSize: 28, fontWeight: 600, lineHeight: 1.3 }}>{value}</Typography>
      {detail && <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{detail}</Typography>}
    </Box>
  );
  const uptimeH = systemInfo ? Math.floor(systemInfo.uptime_seconds / 3600) : 0;
  const uptimeM = systemInfo ? Math.floor((systemInfo.uptime_seconds % 3600) / 60) : 0;
  const closeMcpDialog = () => setShowMcpDialog(false);
  const submitRole = () => {
    if (roleDialog && roleDialog.value.trim()) {
      handleAssignRole(roleDialog.user.id, roleDialog.value.trim());
    }
    setRoleDialog(null);
  };

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      {/* Header */}
      <Box sx={{ borderBottom: 1, borderColor: 'border.default' }}>
        <Box
          sx={{
            maxWidth: 1100,
            mx: 'auto',
            px: { xs: 1, sm: 2 },
            py: 1,
            display: 'flex',
            alignItems: 'center',
            gap: 1,
          }}
        >
          <IconButton aria-label="Back to chat" onClick={() => navigate('/chat')}>
            <ArrowBackIcon />
          </IconButton>
          <Typography component="h1" sx={{ fontSize: 20, fontWeight: 600 }}>
            Admin
          </Typography>
        </Box>
        <Box sx={{ maxWidth: 1100, mx: 'auto', px: { xs: 1, sm: 2 } }}>
          <Tabs
            value={currentTab}
            onChange={(e, v) => setCurrentTab(v)}
            variant="scrollable"
            scrollButtons="auto"
            aria-label="Admin sections"
          >
            <Tab label="MCP servers" />
            <Tab label="Environment variables" />
            <Tab label="System info" />
            <Tab label="Cache management" />
            <Tab label="Users" />
          </Tabs>
        </Box>
      </Box>

      <Box sx={{ maxWidth: 1100, mx: 'auto', p: { xs: 2, sm: 3 } }}>
        <Alert severity="warning" sx={{ mb: 3 }}>
          Changes here can affect system behavior for every user.
        </Alert>

        {/* MCP servers tab */}
        {currentTab === 0 && (
          <Box>
            {sectionHeader(
              'MCP servers',
              mcpConfigPath ? (
                <Typography sx={{ fontSize: 13, color: 'text.muted', fontFamily: mono, overflowWrap: 'anywhere' }}>
                  {mcpConfigPath}
                </Typography>
              ) : null,
              <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                <Button startIcon={<RefreshIcon />} onClick={handleReloadAllMcp} disabled={loading}>
                  Reload tools
                </Button>
                <Button startIcon={<RefreshIcon />} onClick={loadMcpServers} disabled={loading}>
                  Refresh
                </Button>
                <Button variant="contained" startIcon={<AddIcon />} onClick={handleOpenCreateMcp}>
                  Add server
                </Button>
              </Box>
            )}

            {loading ? (
              spinner
            ) : (
              <TableContainer sx={tableSx}>
                <Table sx={{ minWidth: 720 }}>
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
                    {mcpServers.length === 0
                      ? emptyCell(5, 'No MCP servers configured. Add a stdio or remote server to get started.')
                      : mcpServers.map((server) => (
                          <TableRow key={server.name}>
                            <TableCell>
                              <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{server.name}</Typography>
                              {server.description && (
                                <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
                                  {server.description}
                                </Typography>
                              )}
                            </TableCell>
                            <TableCell>
                              <Chip
                                label={server.url ? server.transport || server.type || 'http' : 'stdio'}
                                size="small"
                                variant="outlined"
                              />
                            </TableCell>
                            <TableCell>
                              <Typography sx={{ fontFamily: mono, fontSize: 13, overflowWrap: 'anywhere' }}>
                                {server.url
                                  ? server.url
                                  : `${server.command || ''} ${(server.args || []).join(' ')}`.trim()}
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
                                onChange={() => handleToggleMcpDisabled(server)}
                                inputProps={{
                                  'aria-label': `${server.disabled ? 'Enable' : 'Disable'} ${server.name}`,
                                }}
                              />
                              <Tooltip title="Edit">
                                <IconButton
                                  aria-label={`Edit ${server.name}`}
                                  onClick={() => handleOpenEditMcp(server)}
                                >
                                  <EditIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title="Reload toolchains">
                                <IconButton
                                  aria-label={`Reload toolchains for ${server.name}`}
                                  onClick={() => handleRefreshServer(server.name)}
                                >
                                  <RefreshIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title="Delete">
                                <IconButton
                                  aria-label={`Delete ${server.name}`}
                                  color="error"
                                  onClick={() => setPendingDelete({ kind: 'server', item: server })}
                                >
                                  <DeleteIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                            </TableCell>
                          </TableRow>
                        ))}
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

            <Dialog open={showMcpDialog} onClose={closeMcpDialog} maxWidth="sm" fullWidth>
              <DialogTitle>{editingMcpServer ? 'Edit MCP server' : 'Add MCP server'}</DialogTitle>
              <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, pt: '8px !important' }}>
                <TextField
                  label="Name"
                  value={mcpForm.name}
                  disabled={Boolean(editingMcpServer)}
                  onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })}
                  fullWidth
                  required
                />
                <TextField
                  select
                  label="Transport"
                  value={mcpForm.transportMode}
                  onChange={(e) => setMcpForm({ ...mcpForm, transportMode: e.target.value })}
                  helperText={
                    mcpForm.transportMode === 'stdio'
                      ? 'Runs a local command. Other option: remote URL.'
                      : 'Connects to a remote URL. Other option: local command (stdio).'
                  }
                  fullWidth
                >
                  <MenuItem value="stdio">Local command (stdio)</MenuItem>
                  <MenuItem value="remote">Remote URL</MenuItem>
                </TextField>
                {mcpForm.transportMode === 'stdio' ? (
                  <>
                    <TextField
                      label="Command"
                      value={mcpForm.command}
                      onChange={(e) => setMcpForm({ ...mcpForm, command: e.target.value })}
                      fullWidth
                      slotProps={monoInput}
                    />
                    <TextField
                      label="Arguments, one per line"
                      value={mcpForm.argsText}
                      onChange={(e) => setMcpForm({ ...mcpForm, argsText: e.target.value })}
                      fullWidth
                      multiline
                      minRows={3}
                      placeholder={'src/tools/knowledge/server.py'}
                      slotProps={monoInput}
                    />
                  </>
                ) : (
                  <>
                    <TextField
                      label="URL"
                      value={mcpForm.url}
                      onChange={(e) => setMcpForm({ ...mcpForm, url: e.target.value })}
                      fullWidth
                      placeholder="http://host:port/mcp"
                      slotProps={monoInput}
                    />
                    <TextField
                      label="Transport type"
                      value={mcpForm.transport || mcpForm.type}
                      onChange={(e) =>
                        setMcpForm({
                          ...mcpForm,
                          transport: e.target.value,
                          type: e.target.value,
                        })
                      }
                      fullWidth
                      helperText="sse, http or streamable_http"
                    />
                    <TextField
                      label="Bearer token"
                      value={mcpForm.bearerToken}
                      onChange={(e) => setMcpForm({ ...mcpForm, bearerToken: e.target.value })}
                      fullWidth
                      type="password"
                    />
                  </>
                )}
                <TextField
                  label="Description"
                  value={mcpForm.description}
                  onChange={(e) => setMcpForm({ ...mcpForm, description: e.target.value })}
                  fullWidth
                />
                <TextField
                  label="Environment variables, one KEY=value per line"
                  value={mcpForm.envText}
                  onChange={(e) => setMcpForm({ ...mcpForm, envText: e.target.value })}
                  fullWidth
                  multiline
                  minRows={3}
                  slotProps={monoInput}
                />
                <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Enabled</Typography>
                  <Switch
                    checked={!mcpForm.disabled}
                    onChange={(e) => setMcpForm({ ...mcpForm, disabled: !e.target.checked })}
                    inputProps={{ 'aria-label': 'Enabled' }}
                  />
                </Box>
              </DialogContent>
              <DialogActions>
                <Button variant="outlined" onClick={closeMcpDialog}>
                  Cancel
                </Button>
                <Button variant="contained" onClick={handleSaveMcpServer}>
                  Save
                </Button>
              </DialogActions>
            </Dialog>
          </Box>
        )}

        {/* Environment variables tab */}
        {currentTab === 1 && (
          <Box>
            {sectionHeader(
              'Environment variables',
              null,
              null
            )}

            <Alert severity="info" sx={{ mb: 2 }}>
              Environment variables are loaded from .env files and the system environment. Changes here
              are runtime-only and do not persist on restart.
            </Alert>

            {envLoading ? (
              spinner
            ) : (
              <Box sx={{ ...tableSx, overflowX: 'visible' }}>
                {envVars.length === 0 ? (
                  <Typography sx={{ fontSize: 14, color: 'text.muted', textAlign: 'center', py: 4 }}>
                    No environment variables loaded. Check the backend connection.
                  </Typography>
                ) : (
                  envVars.map((envVar, index) => (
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
                        {envVar.description && (
                          <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 0.5 }}>
                            {envVar.description}
                          </Typography>
                        )}
                        {editingVar === envVar.key ? (
                          <TextField
                            size="small"
                            fullWidth
                            label="Value"
                            value={editValue}
                            onChange={(e) => setEditValue(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                handleUpdateEnvVar(envVar.key, editValue);
                                setEditingVar(null);
                              } else if (e.key === 'Escape') {
                                setEditingVar(null);
                              }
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
                        {editingVar === envVar.key ? (
                          <>
                            <IconButton
                              aria-label={`Save ${envVar.key}`}
                              onClick={() => {
                                handleUpdateEnvVar(envVar.key, editValue);
                                setEditingVar(null);
                              }}
                            >
                              <CheckIcon fontSize="small" />
                            </IconButton>
                            <IconButton aria-label="Cancel editing" onClick={() => setEditingVar(null)}>
                              <CloseIcon fontSize="small" />
                            </IconButton>
                          </>
                        ) : (
                          <IconButton
                            aria-label={`Edit ${envVar.key}`}
                            onClick={() => {
                              setEditingVar(envVar.key);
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
        )}

        {/* System info tab */}
        {currentTab === 2 && (
          <Box>
            {sectionHeader('System info', null, null)}
            {systemLoading ? (
              spinner
            ) : systemInfo ? (
              <>
                <Box sx={statGrid}>
                  {statCard(
                    'Memory',
                    `${systemInfo.memory_percent.toFixed(1)}%`,
                    `${systemInfo.memory_used_mb.toFixed(0)} / ${systemInfo.memory_total_mb.toFixed(0)} MB`
                  )}
                  {statCard(
                    'Storage',
                    `${systemInfo.disk_percent.toFixed(1)}%`,
                    `${systemInfo.disk_used_gb.toFixed(1)} / ${systemInfo.disk_total_gb.toFixed(1)} GB`
                  )}
                  {statCard('Uptime', `${uptimeH}h`, `${uptimeM} minutes`)}
                  {statCard(
                    'Sessions',
                    systemInfo.active_sessions,
                    `${systemInfo.total_connections} active connections`
                  )}
                </Box>

                <Typography component="h3" sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted', mt: 3, mb: 1 }}>
                  System details
                </Typography>
                <Box sx={{ ...tableSx, overflowX: 'visible' }}>
                  {[
                    ['Python version', systemInfo.python_version],
                    ['Platform', systemInfo.platform],
                    ['Server uptime', `${uptimeH} hours ${uptimeM} minutes`],
                  ].map(([label, value], index) => (
                    <Box
                      key={label}
                      sx={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 2,
                        px: 2.5,
                        py: 1.5,
                        borderTop: index > 0 ? 1 : 0,
                        borderColor: 'border.default',
                      }}
                    >
                      <Typography sx={{ fontSize: 14, color: 'text.muted' }}>{label}</Typography>
                      <Typography sx={{ fontSize: 14, fontFamily: mono, textAlign: 'right', overflowWrap: 'anywhere' }}>
                        {value}
                      </Typography>
                    </Box>
                  ))}
                </Box>
              </>
            ) : (
              <Alert severity="info">Loading system information.</Alert>
            )}
          </Box>
        )}

        {/* Cache management tab */}
        {currentTab === 3 && (
          <Box>
            {sectionHeader('Tool chain cache status', null, null)}
            {cacheStatus ? (
              <>
                <Box sx={{ ...statGrid, mb: 3 }}>
                  {statCard('Cache initialized', cacheStatus.cache_initialized ? 'Yes' : 'No')}
                  {statCard('Total servers', cacheStatus.total_servers)}
                  {statCard('Expired servers', mcpServers.filter((s) => s.expired).length)}
                </Box>
                <Box
                  component="pre"
                  sx={{
                    m: 0,
                    p: 2,
                    overflow: 'auto',
                    fontSize: 13,
                    fontFamily: mono,
                    bgcolor: 'surface.code',
                    color: 'text.secondary',
                    border: 1,
                    borderColor: 'border.default',
                    borderRadius: '14px',
                  }}
                >
                  {JSON.stringify(cacheStatus, null, 2)}
                </Box>
              </>
            ) : (
              <Alert severity="info">Connect to chat to initialize the tool cache.</Alert>
            )}
          </Box>
        )}

        {/* Users tab */}
        {currentTab === 4 && (
          <Box>
            {sectionHeader(
              'Users',
              null,
              <Button startIcon={<AddIcon />} variant="contained" onClick={handleCreateUser}>
                Create user
              </Button>
            )}

            {usersLoading ? (
              spinner
            ) : (
              <TableContainer sx={tableSx}>
                <Table sx={{ minWidth: 760 }}>
                  <TableHead>
                    <TableRow>
                      <TableCell>Username</TableCell>
                      <TableCell>Email</TableCell>
                      <TableCell>Roles</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell>Created</TableCell>
                      <TableCell align="right">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {users.length === 0
                      ? emptyCell(6, 'No users found.')
                      : users.map((user) => (
                          <TableRow key={user.id}>
                            <TableCell>{user.username}</TableCell>
                            <TableCell sx={{ overflowWrap: 'anywhere' }}>{user.email}</TableCell>
                            <TableCell>
                              <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', alignItems: 'center' }}>
                                {user.roles.map((role) => (
                                  <Chip
                                    key={role}
                                    label={role}
                                    size="small"
                                    variant="outlined"
                                    onDelete={() => handleRemoveRole(user.id, role)}
                                  />
                                ))}
                                <Tooltip title="Add role">
                                  <IconButton
                                    size="small"
                                    aria-label={`Add role to ${user.username}`}
                                    onClick={() => setRoleDialog({ user, value: '' })}
                                  >
                                    <AddIcon fontSize="small" />
                                  </IconButton>
                                </Tooltip>
                              </Box>
                            </TableCell>
                            <TableCell>
                              <Chip
                                label={user.is_active ? 'Active' : 'Inactive'}
                                size="small"
                                variant="outlined"
                                color={user.is_active ? 'success' : 'default'}
                              />
                            </TableCell>
                            <TableCell>{new Date(user.created_at).toLocaleDateString()}</TableCell>
                            <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                              <Tooltip title="Edit">
                                <IconButton aria-label={`Edit ${user.username}`} onClick={() => handleEditUser(user)}>
                                  <EditIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title="Delete">
                                <IconButton
                                  aria-label={`Delete ${user.username}`}
                                  color="error"
                                  onClick={() => setPendingDelete({ kind: 'user', item: user })}
                                >
                                  <DeleteIcon fontSize="small" />
                                </IconButton>
                              </Tooltip>
                            </TableCell>
                          </TableRow>
                        ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}

            <Dialog open={showUserDialog} onClose={() => setShowUserDialog(false)} maxWidth="sm" fullWidth>
              <DialogTitle>{editingUser ? 'Edit user' : 'Add user'}</DialogTitle>
              <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, pt: '8px !important' }}>
                <TextField
                  fullWidth
                  label="Username"
                  value={userForm.username}
                  onChange={(e) => setUserForm({ ...userForm, username: e.target.value })}
                  required
                />
                <TextField
                  fullWidth
                  label="Email"
                  type="email"
                  value={userForm.email}
                  onChange={(e) => setUserForm({ ...userForm, email: e.target.value })}
                  required
                />
                <TextField
                  fullWidth
                  label={editingUser ? 'New password' : 'Password'}
                  type="password"
                  autoComplete="new-password"
                  value={userForm.password}
                  onChange={(e) => setUserForm({ ...userForm, password: e.target.value })}
                  required={!editingUser}
                  helperText={editingUser ? 'Leave empty to keep the current password' : undefined}
                />
                <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, columnGap: 3 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Active</Typography>
                    <Switch
                      checked={userForm.is_active}
                      onChange={(e) => setUserForm({ ...userForm, is_active: e.target.checked })}
                      inputProps={{ 'aria-label': 'Active' }}
                    />
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Verified</Typography>
                    <Switch
                      checked={userForm.is_verified}
                      onChange={(e) => setUserForm({ ...userForm, is_verified: e.target.checked })}
                      inputProps={{ 'aria-label': 'Verified' }}
                    />
                  </Box>
                </Box>
              </DialogContent>
              <DialogActions>
                <Button variant="outlined" onClick={() => setShowUserDialog(false)}>
                  Cancel
                </Button>
                <Button onClick={handleSaveUser} variant="contained">
                  {editingUser ? 'Save' : 'Create user'}
                </Button>
              </DialogActions>
            </Dialog>

            <Dialog open={Boolean(roleDialog)} onClose={() => setRoleDialog(null)} maxWidth="xs" fullWidth>
              <DialogTitle>Add role</DialogTitle>
              <DialogContent sx={{ pt: '8px !important' }}>
                <TextField
                  fullWidth
                  autoFocus
                  label="Role name"
                  value={roleDialog ? roleDialog.value : ''}
                  onChange={(e) => setRoleDialog({ ...roleDialog, value: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') submitRole();
                  }}
                  helperText={roleDialog ? `Assigned to ${roleDialog.user.username}` : undefined}
                />
              </DialogContent>
              <DialogActions>
                <Button variant="outlined" onClick={() => setRoleDialog(null)}>
                  Cancel
                </Button>
                <Button variant="contained" onClick={submitRole} disabled={!roleDialog || !roleDialog.value.trim()}>
                  Add role
                </Button>
              </DialogActions>
            </Dialog>
          </Box>
        )}
      </Box>

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title={
          pendingDelete
            ? pendingDelete.kind === 'server'
              ? `Delete ${pendingDelete.item.name}?`
              : `Delete ${pendingDelete.item.username}?`
            : ''
        }
        message={
          pendingDelete && pendingDelete.kind === 'server'
            ? "Sparky removes this MCP server from its configuration and its tools stop being available to the agent. This can't be undone."
            : "This account is removed and the user can no longer sign in. This can't be undone."
        }
        confirmLabel="Delete"
        destructive
        busy={deleting}
        onConfirm={handleConfirmDelete}
        onClose={() => setPendingDelete(null)}
      />
    </Box>
  );
}

export default Admin;
