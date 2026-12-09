import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import { useSaveAdminMcpServer } from '../../query/hooks/useAdmin';
import { emptyMcpForm, formToPayload, serverToForm } from './mcpForm';
import { errorText } from './adminUi';

const monoInput = { input: { sx: { fontFamily: (theme) => theme.typography.fontFamilyMono } } };

/** Add (`server` null) or edit an MCP server. */
export default function McpServerDialog({ open, server, onClose, onSaved }) {
  const save = useSaveAdminMcpServer();
  const [form, setForm] = useState(emptyMcpForm);
  const [error, setError] = useState('');
  const isEdit = Boolean(server);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));

  useEffect(() => {
    if (open) {
      setForm(server ? serverToForm(server) : emptyMcpForm());
      setError('');
    }
  }, [open, server]);

  const handleSave = async () => {
    const name = (isEdit ? server.name : form.name).trim();
    if (!name) {
      setError('Server name is required');
      return;
    }
    try {
      await save.mutateAsync({ name, payload: formToPayload(form, { includeName: !isEdit }), isEdit });
      onSaved(name, isEdit);
    } catch (e) {
      setError(errorText(e, 'Failed to save MCP server'));
    }
  };

  return (
    <Dialog open={open} onClose={save.isPending ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{isEdit ? 'Edit MCP server' : 'Add MCP server'}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, pt: '8px !important' }}>
        {error ? <Alert severity="error">{error}</Alert> : null}
        <TextField
          label="Name"
          value={form.name}
          disabled={isEdit}
          onChange={(e) => set({ name: e.target.value })}
          fullWidth
          required
        />
        <TextField
          select
          label="Transport"
          value={form.transportMode}
          onChange={(e) => set({ transportMode: e.target.value })}
          helperText={
            form.transportMode === 'stdio'
              ? 'Runs a local command. Other option: remote URL.'
              : 'Connects to a remote URL. Other option: local command (stdio).'
          }
          fullWidth
        >
          <MenuItem value="stdio">Local command (stdio)</MenuItem>
          <MenuItem value="remote">Remote URL</MenuItem>
        </TextField>
        {form.transportMode === 'stdio' ? (
          <>
            <TextField
              label="Command"
              value={form.command}
              onChange={(e) => set({ command: e.target.value })}
              fullWidth
              slotProps={monoInput}
            />
            <TextField
              label="Arguments, one per line"
              value={form.argsText}
              onChange={(e) => set({ argsText: e.target.value })}
              fullWidth
              multiline
              minRows={3}
              placeholder="src/tools/knowledge/server.py"
              slotProps={monoInput}
            />
          </>
        ) : (
          <>
            <TextField
              label="URL"
              value={form.url}
              onChange={(e) => set({ url: e.target.value })}
              fullWidth
              placeholder="http://host:port/mcp"
              slotProps={monoInput}
            />
            <TextField
              label="Transport type"
              value={form.transport || form.type}
              onChange={(e) => set({ transport: e.target.value, type: e.target.value })}
              fullWidth
              helperText="sse, http or streamable_http"
            />
            <TextField
              label="Bearer token"
              value={form.bearerToken}
              onChange={(e) => set({ bearerToken: e.target.value })}
              fullWidth
              type="password"
            />
          </>
        )}
        <TextField
          label="Description"
          value={form.description}
          onChange={(e) => set({ description: e.target.value })}
          fullWidth
        />
        <TextField
          label="Environment variables, one KEY=value per line"
          value={form.envText}
          onChange={(e) => set({ envText: e.target.value })}
          fullWidth
          multiline
          minRows={3}
          slotProps={monoInput}
        />
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Enabled</Typography>
          <Switch
            checked={!form.disabled}
            onChange={(e) => set({ disabled: !e.target.checked })}
            inputProps={{ 'aria-label': 'Enabled' }}
          />
        </Box>
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={save.isPending}>
          Cancel
        </Button>
        <Button variant="contained" onClick={handleSave} disabled={save.isPending}>
          Save
        </Button>
      </DialogActions>
    </Dialog>
  );
}
