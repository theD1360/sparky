import React from 'react';
import { Alert, Box, Button, Skeleton, Typography } from '@mui/material';

export function BrainSkeleton() {
  return (
    <Box aria-label="Loading the brain" role="status" sx={{ position: 'absolute', inset: 0, p: 3, display: 'flex', flexDirection: 'column', gap: 2, alignItems: 'center', justifyContent: 'center' }}>
      <Skeleton variant="circular" width={160} height={160} />
      <Skeleton variant="text" width={220} />
      <Skeleton variant="text" width={160} />
    </Box>
  );
}

export function BrainEmpty() {
  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', textAlign: 'center', p: 3, gap: 0.5 }}>
      <Typography component="h2" sx={{ fontSize: 18, fontWeight: 500 }}>
        Sparky hasn&apos;t learned anything yet
      </Typography>
      <Typography sx={{ fontSize: 14, color: 'text.muted', maxWidth: 420 }}>
        As you chat, what Sparky learns about topics, about you and about itself shows up here as a map.
      </Typography>
    </Box>
  );
}

export function BrainError({ error, onRetry }) {
  return (
    <Box sx={{ position: 'absolute', inset: 0, p: 3, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={onRetry}>Retry</Button>} sx={{ maxWidth: 520 }}>
        {(error && (error.detail || error.message)) || 'Could not load the brain.'}
      </Alert>
    </Box>
  );
}

export function TruncatedNotice({ shown, total }) {
  return (
    <Alert severity="info" sx={{ borderRadius: 0 }}>
      {typeof total === 'number' && total > shown
        ? `Showing the ${shown.toLocaleString()} strongest of ${total.toLocaleString()} things Sparky knows.`
        : 'Showing only part of what Sparky knows.'}
    </Alert>
  );
}
