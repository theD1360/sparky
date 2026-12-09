import React, { useState } from 'react';
import { Box, Button, ButtonBase, IconButton, Menu, MenuItem, TextField, Typography, Dialog, DialogActions, DialogContent, DialogTitle } from '@mui/material';
import { MoreVert as MoreIcon } from '@mui/icons-material';

export const ALL = 'all';
export const UNSORTED = 'unsorted';

const itemSx = (active) => ({
  flex: 1,
  minWidth: 0,
  height: 36,
  px: 1.25,
  gap: 1,
  justifyContent: 'space-between',
  borderRadius: '8px',
  fontSize: 14,
  fontWeight: active ? 600 : 400,
  color: active ? 'primary.main' : 'text.primary',
  bgcolor: active ? 'surface.hover' : 'transparent',
  '&:hover': { bgcolor: 'surface.hover' },
});

/**
 * Collection selector: a column on wide screens, a horizontally scrolling row on narrow ones (same markup).
 * `onRename(collection)` and `onDelete(collection)` open the page's dialogs.
 */
export function CollectionsPanel({ collections, selected, onSelect, allCount, unsortedCount, onRename, onDelete, hideUnsorted = false, canManage = () => true }) {
  const [menu, setMenu] = useState({ anchor: null, collection: null });
  // "Personal" and one group per team, with headings only once a team's collections exist.
  const personal = collections.filter((c) => !c.team_id);
  const teamNames = [...new Set(collections.filter((c) => c.team_id).map((c) => c.team_id))];
  const grouped = teamNames.length > 0;
  const groups = [
    { key: 'personal', label: 'Personal', items: personal },
    ...teamNames.map((id) => {
      const items = collections.filter((c) => c.team_id === id);
      return { key: id, label: items[0].team_name || 'Team', items };
    }),
  ].filter((g) => g.items.length);
  const closeMenu = () => setMenu({ anchor: null, collection: null });
  const entry = (id, name, count, extra = null) => (
    <Box component="li" key={id} sx={{ display: 'flex', alignItems: 'center', flexShrink: 0, minWidth: { xs: 140, md: 0 } }}>
      <ButtonBase onClick={() => onSelect(id)} aria-current={selected === id ? 'true' : undefined} sx={itemSx(selected === id)}>
        <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>
        <Box component="span" sx={{ fontSize: 12, fontWeight: 400, color: 'text.muted', fontVariantNumeric: 'tabular-nums', textAlign: 'right' }}>{count}</Box>
      </ButtonBase>
      {extra}
    </Box>
  );
  return (
    <Box
      component="nav"
      aria-label="Collections"
      sx={{ width: { xs: '100%', md: 220 }, flexShrink: 0, minWidth: 0, boxSizing: 'border-box', pl: { md: 2.5 }, borderLeft: { md: 1 }, borderColor: { md: 'border.default' } }}
    >
      <Typography component="h2" sx={{ fontSize: 12, fontWeight: 600, letterSpacing: '0.06em', textTransform: 'uppercase', color: 'text.muted', px: 1.25, mb: 1 }}>
        Collections
      </Typography>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: { xs: 'row', md: 'column' }, overflowX: { xs: 'auto', md: 'visible' }, gap: 0.5 }}>
        {entry(ALL, 'All', allCount)}
        {hideUnsorted ? null : entry(UNSORTED, 'Unsorted', unsortedCount)}
        {groups.map((g) => (
          <React.Fragment key={g.key}>
            {grouped ? (
              <Typography component="li" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', px: 1.25, pt: 1.5, flexShrink: 0, display: 'flex', alignItems: 'center' }}>
                {g.label}
              </Typography>
            ) : null}
            {g.items.map((c) =>
              entry(
                c.id,
                c.name,
                c.documents,
                canManage(c) ? (
                  <IconButton size="small" aria-label={`Options for ${c.name}`} sx={{ color: 'text.muted' }} onClick={(e) => setMenu({ anchor: e.currentTarget, collection: c })}>
                    <MoreIcon fontSize="small" />
                  </IconButton>
                ) : null
              )
            )}
          </React.Fragment>
        ))}
      </Box>
      <Menu anchorEl={menu.anchor} open={Boolean(menu.anchor)} onClose={closeMenu}>
        <MenuItem onClick={() => { const c = menu.collection; closeMenu(); onRename(c); }}>Rename</MenuItem>
        <MenuItem onClick={() => { const c = menu.collection; closeMenu(); onDelete(c); }}>Delete</MenuItem>
      </Menu>
    </Box>
  );
}

/**
 * Create (collection null) or rename. `onSubmit(name)` returns a promise; a rejection's `detail`
 * (409 duplicate or reserved name) is shown under the field and the dialog stays open.
 */
export function CollectionDialog({ open, collection, onSubmit, onClose, teams = [], defaultTeamId = '' }) {
  const [name, setName] = useState('');
  const [teamId, setTeamId] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [seen, setSeen] = useState(null);
  const key = open ? (collection ? collection.id : 'new') : null;
  if (key !== seen) {
    setSeen(key);
    setName(collection ? collection.name : '');
    setTeamId(collection ? '' : defaultTeamId);
    setError('');
  }
  const trimmed = name.trim();
  const submit = async (e) => {
    e.preventDefault();
    if (!trimmed || busy) return;
    setBusy(true);
    setError('');
    try {
      await onSubmit(trimmed, teamId || null);
      onClose();
    } catch (err) {
      setError((err && (err.detail || err.message)) || 'Could not save the collection.');
    }
    setBusy(false);
  };
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="xs" fullWidth>
      <Box component="form" onSubmit={submit}>
        <DialogTitle>{collection ? 'Rename collection' : 'New collection'}</DialogTitle>
        <DialogContent>
          <TextField
            autoFocus
            fullWidth
            margin="dense"
            label="Name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            inputProps={{ maxLength: 60 }}
            error={Boolean(error)}
            helperText={error || ' '}
          />
          {!collection && teams.length > 0 ? (
            <TextField select fullWidth margin="dense" label="For" value={teamId} onChange={(e) => setTeamId(e.target.value)} SelectProps={{ native: true }}
              helperText={teamId ? 'Every member of the team can read, search and cite its documents.' : ' '}>
              <option value="">Personal (only you)</option>
              {teams.map((t) => (
                <option key={t.id} value={t.id}>{`Team: ${t.name}`}</option>
              ))}
            </TextField>
          ) : null}
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={!trimmed || busy}>{collection ? 'Save' : 'Create'}</Button>
        </DialogActions>
      </Box>
    </Dialog>
  );
}
