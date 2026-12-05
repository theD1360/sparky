import React, { useEffect, useState } from 'react';
import { isReservedSpeaker, MAX_SPEAKER_CHARS } from '../../query/chatCache';
import { Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, TextField } from '@mui/material';

/**
 * "Someone else is talking…": name who is driving this chat when it is not the account owner (for
 * example another assistant working on your behalf). Save sets the name, Clear says it is the owner again.
 */
function SpeakerDialog({ open, speaker = '', onSave, onClear, onClose }) {
  const [value, setValue] = useState(speaker);
  useEffect(() => {
    if (open) setValue(speaker);
  }, [open, speaker]);
  const name = value.trim();
  const reserved = isReservedSpeaker(name);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (name) onSave(name);
        }}
      >
        <DialogTitle>Someone else is talking</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            Name who is writing in this chat. Sparky won&apos;t store what they say as facts or preferences about you.
          </DialogContentText>
          <TextField
            autoFocus
            fullWidth
            size="small"
            label="Name"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            error={reserved}
            helperText={reserved ? 'That name means you or Sparky. Use the name of whoever is writing.' : undefined}
            slotProps={{ htmlInput: { maxLength: MAX_SPEAKER_CHARS } }}
          />
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={onClear} disabled={!speaker}>
            Clear
          </Button>
          <Button type="submit" variant="contained" disabled={!name || reserved}>
            Save
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

export default SpeakerDialog;
