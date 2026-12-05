import React from 'react';
import { Box } from '@mui/material';

/**
 * One fixed column for every app toast: top-right of the main area below the 56px header (16px inset),
 * top-centre on phone widths. Toasts inside it stack (newest below) instead of overlapping, and it never
 * reaches the composer at the bottom or the chat title at the top-left. The column ignores pointer
 * events itself; each toast takes them back.
 */
export function ToastStack({ children }) {
  return (
    <Box
      data-testid="toast-stack"
      sx={{
        position: 'fixed',
        top: 72,
        right: 16,
        left: { xs: 16, sm: 'auto' },
        zIndex: (theme) => theme.zIndex.snackbar,
        display: 'flex',
        flexDirection: 'column',
        alignItems: { xs: 'center', sm: 'flex-end' },
        gap: 1,
        pointerEvents: 'none',
        '& > *': { pointerEvents: 'auto' },
      }}
    >
      {children}
    </Box>
  );
}

/** Snackbar props that keep a Snackbar in the stack's flow instead of fixed to the viewport. */
export const stackedSnackbarSx = { position: 'static', transform: 'none', maxWidth: '100%' };

/** Opaque, bordered, elevated surface with readable text in both themes. */
export const toastAlertSx = {
  bgcolor: 'background.paper',
  color: 'text.primary',
  alignItems: 'center',
  border: 1,
  borderColor: 'divider',
  boxShadow: (theme) =>
    theme.palette.mode === 'dark' ? '0 8px 24px rgba(0,0,0,0.6)' : '0 8px 24px rgba(0,0,0,0.16)',
  opacity: 1,
};
