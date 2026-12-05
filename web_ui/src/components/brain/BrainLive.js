import React from 'react';
import { Box, Typography } from '@mui/material';

/** "Live" while the socket that carries knowledge events is connected, "Reconnecting" (map polls) when not. */
export function LiveIndicator({ socketUp }) {
  return (
    <Box
      title={socketUp ? 'The map updates as Sparky learns.' : 'Connection lost. Checking for changes every 30 seconds.'}
      sx={{ display: 'flex', alignItems: 'center', gap: 0.75, px: 1, py: 0.25, borderRadius: '999px', bgcolor: 'surface.raised', border: 1, borderColor: 'border.default' }}
    >
      <Box aria-hidden="true" sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: socketUp ? 'success.main' : 'warning.main' }} />
      <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{socketUp ? 'Live' : 'Reconnecting'}</Typography>
    </Box>
  );
}

/** Announces "+3 new, -1 removed" politely; the region stays mounted so screen readers pick the text up. */
export function ChangeToast({ message }) {
  return (
    <Box role="status" aria-live="polite" sx={{ minHeight: 0 }}>
      {message && (
        <Typography sx={{ fontSize: 12, px: 1, py: 0.25, borderRadius: '999px', bgcolor: 'surface.raised', border: 1, borderColor: 'border.default', color: 'text.primary' }}>
          {message}
        </Typography>
      )}
    </Box>
  );
}
