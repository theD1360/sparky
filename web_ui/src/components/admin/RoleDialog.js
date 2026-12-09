import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  TextField,
  Typography,
} from '@mui/material';
import { useSaveAdminRole } from '../../query/hooks/useAdminRoles';
import { errorText } from './adminUi';

/** The built-in site admin always has every site permission: shown all checked and locked. */
export const isAdminRole = (role) => Boolean(role && role.builtin && role.scope === 'site' && role.name === 'admin');

/** Catalog entries of one scope, grouped by the part of the name before the first dot. */
export function groupPermissions(catalog, scope) {
  const groups = [];
  catalog
    .filter((p) => p.scope === scope)
    .forEach((p) => {
      const key = p.name.split('.')[0];
      let group = groups.find((g) => g.key === key);
      if (!group) {
        group = { key, items: [] };
        groups.push(group);
      }
      group.items.push(p);
    });
  return groups;
}

const label = (key) => key.charAt(0).toUpperCase() + key.slice(1);

/** Create (`role` null) or edit a role. `catalog` is the permission catalog from the API. */
export default function RoleDialog({ open, role, catalog, onClose, onSaved }) {
  const save = useSaveAdminRole();
  const isEdit = Boolean(role);
  const locked = isAdminRole(role);
  const [form, setForm] = useState({ name: '', description: '', scope: 'site' });
  const [selected, setSelected] = useState([]);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setForm(
      role
        ? { name: role.name, description: role.description || '', scope: role.scope }
        : { name: '', description: '', scope: 'site' }
    );
    setSelected(role ? [...(role.permissions || [])] : []);
    setError('');
  }, [open, role]);

  const groups = useMemo(() => groupPermissions(catalog, form.scope), [catalog, form.scope]);
  const checked = (name) => locked || selected.includes(name);

  const toggle = (name, on) => setSelected((cur) => (on ? [...cur, name] : cur.filter((n) => n !== name)));
  const changeScope = (scope) => {
    // Permissions belong to one scope: drop the ones the new scope does not have.
    const allowed = new Set(catalog.filter((p) => p.scope === scope).map((p) => p.name));
    setForm((f) => ({ ...f, scope }));
    setSelected((cur) => cur.filter((n) => allowed.has(n)));
  };

  const handleSave = async () => {
    if (!form.name.trim()) {
      setError('Role name is required');
      return;
    }
    const body = { description: form.description };
    if (!isEdit) {
      body.name = form.name.trim();
      body.scope = form.scope;
    } else if (!role.builtin && form.name.trim() !== role.name) {
      body.name = form.name.trim();
    }
    if (!locked) body.permissions = selected;
    try {
      const saved = await save.mutateAsync({ id: role ? role.id : null, body });
      onSaved(saved, isEdit);
    } catch (e) {
      setError(errorText(e, 'Failed to save role'));
    }
  };

  return (
    <Dialog open={open} onClose={save.isPending ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{isEdit ? `Edit role` : 'Create role'}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, pt: '8px !important' }}>
        {error ? <Alert severity="error">{error}</Alert> : null}
        <TextField
          label="Name"
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
          fullWidth
          required
          disabled={isEdit && role.builtin}
          helperText={isEdit && role.builtin ? 'Built-in roles cannot be renamed' : undefined}
        />
        <TextField
          label="Description"
          value={form.description}
          onChange={(e) => setForm({ ...form, description: e.target.value })}
          fullWidth
        />
        <TextField
          select
          label="Scope"
          value={form.scope}
          onChange={(e) => changeScope(e.target.value)}
          disabled={isEdit}
          helperText={
            isEdit
              ? 'The scope cannot be changed after the role is created'
              : form.scope === 'site'
                ? 'A site role applies across the whole server.'
                : 'A team role applies inside one team.'
          }
          fullWidth
        >
          <MenuItem value="site">Site</MenuItem>
          <MenuItem value="team">Team</MenuItem>
        </TextField>

        <Box component="fieldset" sx={{ border: 0, p: 0, m: 0, minWidth: 0 }}>
          <Typography component="legend" sx={{ fontSize: 15, fontWeight: 600, mb: 0.5 }}>
            Permissions
          </Typography>
          {locked ? (
            <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1 }}>
              The built-in admin role always has every site permission.
            </Typography>
          ) : null}
          {groups.length === 0 ? (
            <Typography sx={{ fontSize: 13, color: 'text.muted' }}>No permissions are defined for this scope.</Typography>
          ) : (
            groups.map((group) => (
              <Box key={group.key} sx={{ mt: 1.5 }}>
                <Typography sx={{ fontSize: 13, fontWeight: 600, color: 'text.muted', textTransform: 'uppercase', letterSpacing: 0.4 }}>
                  {label(group.key)}
                </Typography>
                {group.items.map((p) => (
                  <FormControlLabel
                    key={p.name}
                    sx={{ display: 'flex', alignItems: 'flex-start', mr: 0, mt: 0.5 }}
                    control={
                      <Checkbox
                        size="small"
                        checked={checked(p.name)}
                        disabled={locked}
                        onChange={(e) => toggle(p.name, e.target.checked)}
                        sx={{ pt: 0.5 }}
                      />
                    }
                    label={
                      <Box>
                        <Typography sx={{ fontSize: 14, fontFamily: (t) => t.typography.fontFamilyMono }}>
                          {p.name}
                        </Typography>
                        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{p.description}</Typography>
                      </Box>
                    }
                  />
                ))}
              </Box>
            ))
          )}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={save.isPending}>
          Cancel
        </Button>
        <Button variant="contained" onClick={handleSave} disabled={save.isPending}>
          {isEdit ? 'Save' : 'Create role'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
