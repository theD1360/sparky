import React, { useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, TextField } from '@mui/material';
import { useCollections, useKeepDocument } from '../../query/hooks/useDocuments';

/**
 * Keep a chat attachment in the library: pick a collection (or Unsorted), then keep. `onKept(item)` runs on
 * success. Mount it only while open (it loads the collections).
 */
export default function KeepDialog({ open, filename, documentId, onClose, onKept }) {
  const { collections } = useCollections();
  const keep = useKeepDocument();
  const [target, setTarget] = useState('');
  const [error, setError] = useState('');
  const submit = async () => {
    setError('');
    try {
      const item = await keep.mutateAsync({ id: documentId, kept: true, collectionId: target || null });
      if (onKept) onKept(item);
      onClose();
    } catch (e) {
      setError((e && (e.detail || e.message)) || 'Could not keep the file.');
    }
  };
  return (
    <Dialog open={open} onClose={keep.isPending ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>Keep in library</DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 1 }}>{`"${filename}" is deleted with this chat unless you keep it.`}</DialogContentText>
        {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
        <TextField select fullWidth margin="dense" label="Collection" value={target} onChange={(e) => setTarget(e.target.value)} SelectProps={{ native: true }}>
          <option value="">Unsorted</option>
          {collections.map((c) => (
            <option key={c.id} value={c.id}>{c.name}</option>
          ))}
        </TextField>
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={keep.isPending}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={keep.isPending}>Keep</Button>
      </DialogActions>
    </Dialog>
  );
}
