import React, { useState } from 'react';
import { Box, Button, ButtonBase, IconButton, Menu, MenuItem, TextField, Dialog, DialogActions, DialogContent, DialogTitle } from '@mui/material';
import { Add as AddIcon, MoreVert as MoreIcon } from '@mui/icons-material';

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
 * `onCreate()`, `onRename(collection)` and `onDelete(collection)` open the page's dialogs.
 */
export function CollectionsPanel({ collections, selected, onSelect, allCount, unsortedCount, onCreate, onRename, onDelete }) {
  const [menu, setMenu] = useState({ anchor: null, collection: null });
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
    <Box component="nav" aria-label="Collections" sx={{ width: { xs: '100%', md: 190 }, flexShrink: 0, minWidth: 0 }}>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: { xs: 'row', md: 'column' }, overflowX: { xs: 'auto', md: 'visible' }, gap: 0.5 }}>
        {entry(ALL, 'All', allCount)}
        {entry(UNSORTED, 'Unsorted', unsortedCount)}
        {collections.map((c) =>
          entry(
            c.id,
            c.name,
            c.documents,
            <IconButton size="small" aria-label={`Options for ${c.name}`} sx={{ color: 'text.muted' }} onClick={(e) => setMenu({ anchor: e.currentTarget, collection: c })}>
              <MoreIcon fontSize="small" />
            </IconButton>
          )
        )}
      </Box>
      <Button size="small" color="inherit" startIcon={<AddIcon />} onClick={onCreate} sx={{ mt: 0.5, color: 'text.muted', textTransform: 'none', fontWeight: 400, '&:hover': { bgcolor: 'surface.hover' } }}>
        New collection
      </Button>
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
export function CollectionDialog({ open, collection, onSubmit, onClose }) {
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [seen, setSeen] = useState(null);
  const key = open ? (collection ? collection.id : 'new') : null;
  if (key !== seen) {
    setSeen(key);
    setName(collection ? collection.name : '');
    setError('');
  }
  const trimmed = name.trim();
  const submit = async (e) => {
    e.preventDefault();
    if (!trimmed || busy) return;
    setBusy(true);
    setError('');
    try {
      await onSubmit(trimmed);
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
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={!trimmed || busy}>{collection ? 'Save' : 'Create'}</Button>
        </DialogActions>
      </Box>
    </Dialog>
  );
}
