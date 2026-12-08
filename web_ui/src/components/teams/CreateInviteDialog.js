import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField } from '@mui/material';
import { errorText } from '../admin/adminUi';
import { InviteLink } from './inviteUi';

const initial = { team_id: '', team_role_id: '', site_role: 'user', days: '7', max_uses: '', note: '' };

/**
 * Create an invitation, then show its link once.
 *
 * `mode="site"`: an admin invite (optional team, team role and a site role); `teams`, `teamRoles` and
 * `siteRoles` fill the pickers. `mode="team"`: an invite to one team (`teamRoles` it may give).
 * `create(body)` resolves with the new invite (its one-time `link` included).
 */
export default function CreateInviteDialog({ open, onClose, mode = 'site', teams = [], teamRoles = [], siteRoles = ['user'], create, busy }) {
  const [form, setForm] = useState(initial);
  const [error, setError] = useState('');
  const [created, setCreated] = useState(null);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));

  useEffect(() => {
    if (!open) return;
    const member = teamRoles.find((r) => r.name === 'member');
    setForm({ ...initial, team_role_id: member ? member.id : '' });
    setError('');
    setCreated(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const showTeamRole = mode === 'team' || Boolean(form.team_id);

  const submit = async () => {
    setError('');
    const body = { expires_in_days: Number(form.days) || 7 };
    if (form.max_uses) body.max_uses = Number(form.max_uses);
    if (form.note.trim()) body.note = form.note.trim();
    if (mode === 'site') {
      body.site_role = form.site_role;
      if (form.team_id) body.team_id = form.team_id;
    }
    if (showTeamRole && form.team_role_id) body.team_role_id = form.team_role_id;
    try {
      setCreated(await create(body));
    } catch (e) {
      setError(errorText(e, 'Failed to create invitation'));
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{created ? 'Invitation created' : 'Create invitation'}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
        {error ? <Alert severity="error">{error}</Alert> : null}
        {created ? (
          <InviteLink link={created.link} />
        ) : (
          <>
            {mode === 'site' ? (
              <TextField
                select
                label="Team"
                value={form.team_id}
                onChange={(e) => set({ team_id: e.target.value })}
                slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}
                helperText="Optional. The person joins this team when they accept."
              >
                <option value="">No team</option>
                {teams.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </TextField>
            ) : null}
            {showTeamRole ? (
              <TextField
                select
                label="Team role"
                value={form.team_role_id}
                onChange={(e) => set({ team_role_id: e.target.value })}
                slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}
              >
                {teamRoles.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </TextField>
            ) : null}
            {mode === 'site' ? (
              <TextField
                select
                label="Site role"
                value={form.site_role}
                onChange={(e) => set({ site_role: e.target.value })}
                slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}
                helperText="Given to a new account created with this invitation."
              >
                {siteRoles.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </TextField>
            ) : null}
            <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 2 }}>
              <TextField
                label="Expires in (days)"
                type="number"
                value={form.days}
                onChange={(e) => set({ days: e.target.value })}
                slotProps={{ htmlInput: { min: 1, max: 30 } }}
                helperText="1 to 30 days"
              />
              <TextField
                label="Max uses"
                type="number"
                value={form.max_uses}
                onChange={(e) => set({ max_uses: e.target.value })}
                slotProps={{ htmlInput: { min: 1 } }}
                helperText="Empty: no limit"
              />
            </Box>
            <TextField label="Note" value={form.note} onChange={(e) => set({ note: e.target.value })} helperText="Only you and other managers see it" />
          </>
        )}
      </DialogContent>
      <DialogActions>
        {created ? (
          <Button variant="contained" onClick={onClose}>
            Done
          </Button>
        ) : (
          <>
            <Button variant="outlined" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button variant="contained" onClick={submit} disabled={busy}>
              Create invitation
            </Button>
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}

