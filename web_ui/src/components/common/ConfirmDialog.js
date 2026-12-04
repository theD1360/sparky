import React from 'react';
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
} from '@mui/material';

/**
 * Small confirmation dialog. Replaces `window.confirm`.
 *
 * `destructive` renders the confirm action as a red text button instead of the
 * primary (accent) button, so a delete never looks like the recommended action.
 */
function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  destructive = false,
  busy = false,
  onConfirm,
  onClose,
}) {
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{title}</DialogTitle>
      {message ? (
        <DialogContent>
          <DialogContentText>{message}</DialogContentText>
        </DialogContent>
      ) : null}
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={busy}>
          {cancelLabel}
        </Button>
        {destructive ? (
          <Button color="error" onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </Button>
        ) : (
          <Button variant="contained" onClick={onConfirm} disabled={busy} autoFocus>
            {confirmLabel}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}

export default ConfirmDialog;
