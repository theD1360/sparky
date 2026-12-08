import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import { useSaveAdminUser, useSetAdminUserRoles } from '../../query/hooks/useAdmin';
import { errorText } from './adminUi';

const blank = () => ({ username: '', email: '', password: '', is_active: true, is_verified: false });

/**
 * Create (`user` null) or edit a user. Roles are picked from `roleOptions` (existing site roles). A new user
 * is created with its roles; for an existing one the fields are saved, then the roles are replaced in one call
 * (when they changed), and a refusal (403, 409) is shown here.
 */
export default function UserDialog({ open, user, roleOptions, onClose, onSaved }) {
  const save = useSaveAdminUser();
  const setRoles = useSetAdminUserRoles();
  const isEdit = Boolean(user);
  const [form, setForm] = useState(blank);
  const [roles, setPicked] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));

  useEffect(() => {
    if (!open) return;
    if (user) {
      setForm({
        username: user.username,
        email: user.email,
        password: '',
        is_active: user.is_active,
        is_verified: user.is_verified,
      });
      setPicked(user.roles || []);
    } else {
      setForm(blank());
      setPicked(roleOptions.includes('user') ? ['user'] : []);
    }
    setError('');
    // roleOptions is read once when the dialog opens
  }, [open, user]); // eslint-disable-line react-hooks/exhaustive-deps

  const options = Array.from(new Set([...roleOptions, ...roles]));

  const handleSave = async () => {
    setError('');
    setBusy(true);
    try {
      const body = { ...form };
      if (isEdit) {
        if (!body.password) delete body.password; // keep the current password
        await save.mutateAsync({ userId: user.id, body });
        const before = user.roles || [];
        if (roles.length !== before.length || roles.some((r) => !before.includes(r))) {
          await setRoles.mutateAsync({ userId: user.id, roles });
        }
      } else {
        await save.mutateAsync({ userId: null, body: { ...body, roles } });
      }
      onSaved(form.username, isEdit);
    } catch (e) {
      setError(errorText(e, 'Failed to save user'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{isEdit ? 'Edit user' : 'Create user'}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, pt: '8px !important' }}>
        {error ? <Alert severity="error">{error}</Alert> : null}
        <TextField
          fullWidth
          label="Username"
          value={form.username}
          onChange={(e) => set({ username: e.target.value })}
          required
        />
        <TextField
          fullWidth
          label="Email"
          type="email"
          value={form.email}
          onChange={(e) => set({ email: e.target.value })}
          required
        />
        <TextField
          fullWidth
          label={isEdit ? 'New password' : 'Password'}
          type="password"
          autoComplete="new-password"
          value={form.password}
          onChange={(e) => set({ password: e.target.value })}
          required={!isEdit}
          helperText={isEdit ? 'Leave empty to keep the current password' : undefined}
        />
        <TextField
          select
          fullWidth
          label="Roles"
          value={roles}
          onChange={(e) => setPicked(typeof e.target.value === 'string' ? e.target.value.split(',') : e.target.value)}
          helperText="Site roles. Create or change roles in the Roles section."
          slotProps={{
            select: {
              multiple: true,
              renderValue: (selected) => (
                <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                  {selected.map((r) => (
                    <Chip key={r} label={r} size="small" variant="outlined" />
                  ))}
                </Box>
              ),
            },
          }}
        >
          {options.map((r) => (
            <MenuItem key={r} value={r}>
              {r}
            </MenuItem>
          ))}
        </TextField>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, columnGap: 3 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Active</Typography>
            <Switch
              checked={form.is_active}
              onChange={(e) => set({ is_active: e.target.checked })}
              inputProps={{ 'aria-label': 'Active' }}
            />
          </Box>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Typography sx={{ fontSize: 15, fontWeight: 500 }}>Verified</Typography>
            <Switch
              checked={form.is_verified}
              onChange={(e) => set({ is_verified: e.target.checked })}
              inputProps={{ 'aria-label': 'Verified' }}
            />
          </Box>
        </Box>
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button onClick={handleSave} variant="contained" disabled={busy}>
          {isEdit ? 'Save' : 'Create user'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
