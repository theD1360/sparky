import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Stack,
  TextField,
  Typography,
  useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { useAddUserMcpServer, useUpdateUserMcpServer, useTestUserMcpServer } from '../../query/hooks/useUserMcpServers';

export const TRANSPORTS = [
  ['streamable_http', 'Streamable HTTP (recommended)'],
  ['sse', 'Server-sent events (SSE)'],
  ['http', 'HTTP'],
];

const isMasked = (token) => typeof token === 'string' && token.startsWith('***');

const emptyForm = (server) => ({
  name: server ? server.name : '',
  url: server ? server.url || '' : '',
  transport: server ? server.transport || server.type || 'streamable_http' : 'streamable_http',
  description: server ? server.description || '' : '',
  bearerToken: '',
});

/**
 * Add or edit a personal MCP server. `server` is the row being edited, or null to add.
 * Token on edit: a saved (masked) token is kept unless Replace or Remove is chosen.
 */
export default function ServerDialog({ open, server, onClose }) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const editing = Boolean(server);
  const savedToken = editing && isMasked(server.bearerToken) ? server.bearerToken : null;
  const [form, setForm] = useState(emptyForm(server));
  const [tokenMode, setTokenMode] = useState('keep'); // keep | replace | remove (only with a saved token)
  const [testResult, setTestResult] = useState(null);
  const [error, setError] = useState('');
  const add = useAddUserMcpServer();
  const update = useUpdateUserMcpServer();
  const test = useTestUserMcpServer();
  const saving = add.isPending || update.isPending;

  useEffect(() => {
    if (open) {
      setForm(emptyForm(server));
      setTokenMode('keep');
      setTestResult(null);
      setError('');
    }
  }, [open, server]);

  const set = (key) => (e) => {
    setForm((f) => ({ ...f, [key]: e.target.value }));
    setTestResult(null);
  };
  const valid = form.url.trim() && (editing || form.name.trim());

  // undefined = leave the token alone, '' = remove it, other = set it.
  const tokenValue = () => {
    if (savedToken) {
      if (tokenMode === 'remove') return '';
      if (tokenMode === 'replace' && form.bearerToken) return form.bearerToken;
      return undefined;
    }
    return form.bearerToken || undefined;
  };

  const definition = () => {
    const payload = {
      url: form.url.trim(),
      transport: form.transport,
      description: form.description.trim() || undefined,
    };
    const token = tokenValue();
    if (token !== undefined) payload.bearerToken = token;
    return payload;
  };

  const handleTest = async () => {
    setTestResult(null);
    try {
      const payload = { ...definition(), name: (editing ? server.name : form.name.trim()) || undefined };
      if (editing) payload.server_name = server.name;
      const result = await test.mutateAsync(payload);
      setTestResult({ ok: Boolean(result && result.ok), tools: (result && result.tools) || [], error: result && result.error });
    } catch (e) {
      setTestResult({ ok: false, tools: [], error: e.detail || e.message || 'Connection test failed' });
    }
  };

  const handleSave = async () => {
    setError('');
    try {
      if (editing) {
        await update.mutateAsync({ name: server.name, payload: definition() });
      } else {
        await add.mutateAsync({ name: form.name.trim(), ...definition() });
      }
      onClose();
    } catch (e) {
      setError(e.detail || e.message || 'Failed to save MCP server');
    }
  };

  const busy = saving || test.isPending;

  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} fullWidth maxWidth="sm" fullScreen={fullScreen}>
      <DialogTitle>{editing ? `Edit ${server.name}` : 'Add server'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField
            label="Name"
            fullWidth
            required={!editing}
            disabled={editing}
            value={form.name}
            onChange={set('name')}
          />
          <TextField
            label="URL"
            fullWidth
            required
            value={form.url}
            onChange={set('url')}
            placeholder="https://example.com/mcp"
          />
          <TextField select label="Connection type" fullWidth value={form.transport} onChange={set('transport')}>
            {TRANSPORTS.map(([value, label]) => (
              <MenuItem key={value} value={value}>
                {label}
              </MenuItem>
            ))}
          </TextField>
          {savedToken && tokenMode !== 'replace' ? (
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                flexWrap: 'wrap',
                gap: 1,
                p: 1.5,
                border: 1,
                borderColor: 'border.default',
                borderRadius: 1,
              }}
            >
              <Typography sx={{ flex: 1, fontSize: 14, color: tokenMode === 'remove' ? 'text.muted' : 'text.primary' }}>
                {tokenMode === 'remove'
                  ? 'Token will be removed'
                  : `Token saved · ••••${savedToken.replace(/^\*+/, '')}`}
              </Typography>
              <Button size="small" onClick={() => setTokenMode('replace')}>
                Replace
              </Button>
              {tokenMode === 'remove' ? (
                <Button size="small" onClick={() => setTokenMode('keep')}>
                  Undo
                </Button>
              ) : (
                <Button size="small" color="error" onClick={() => setTokenMode('remove')}>
                  Remove
                </Button>
              )}
            </Box>
          ) : (
            <TextField
              label={savedToken ? 'New bearer token' : 'Bearer token (optional)'}
              fullWidth
              type="password"
              autoComplete="off"
              value={form.bearerToken}
              onChange={set('bearerToken')}
            />
          )}
          <TextField label="Description (optional)" fullWidth value={form.description} onChange={set('description')} />
        </Stack>
        <Box aria-live="polite" sx={{ mt: 2 }}>
          {testResult ? (
            testResult.ok ? (
              <Alert severity="success">
                Connected · {testResult.tools.length} {testResult.tools.length === 1 ? 'tool' : 'tools'}
                {testResult.tools.length ? (
                  <Typography component="div" sx={{ fontSize: 13, fontFamily: 'fontFamilyMono' }}>
                    {testResult.tools
                      .slice(0, 5)
                      .map((t) => t.name)
                      .join(', ')}
                    {testResult.tools.length > 5 ? ', …' : ''}
                  </Typography>
                ) : null}
              </Alert>
            ) : (
              <Alert severity="error">{testResult.error || 'Could not connect'}</Alert>
            )
          ) : null}
          {error ? (
            <Alert severity="error" sx={{ mt: testResult ? 1 : 0 }}>
              {error}
            </Alert>
          ) : null}
        </Box>
      </DialogContent>
      <DialogActions sx={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 1 }}>
        <Button
          variant="outlined"
          onClick={handleTest}
          disabled={busy || !form.url.trim()}
          startIcon={test.isPending ? <CircularProgress size={16} /> : null}
        >
          Test connection
        </Button>
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="contained"
            onClick={handleSave}
            disabled={busy || !valid}
            startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
          >
            {editing ? 'Save' : 'Add'}
          </Button>
        </Box>
      </DialogActions>
    </Dialog>
  );
}
