import React from 'react';
import { Alert, Box, Button, CircularProgress, TableCell, TableRow, Typography } from '@mui/material';

/** The bordered surface that holds a table or a list. */
export const surfaceSx = {
  border: 1,
  borderColor: 'border.default',
  borderRadius: '14px',
  bgcolor: 'surface.paper',
};

export const tableSx = { ...surfaceSx, overflowX: 'auto' };

/** Text for a failed admin call: the server's own message when it gave one. */
export const errorText = (error, fallback) => (error && (error.detail || error.message)) || fallback;

/** Page header of a pane: title, one-line description and the primary action(s) on the right. */
export function PaneHeader({ title, description, actions }) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: 1.5,
        mb: 2.5,
      }}
    >
      <Box sx={{ minWidth: 0, maxWidth: 640 }}>
        <Typography component="h2" sx={{ fontSize: 20, fontWeight: 600 }}>
          {title}
        </Typography>
        {description ? (
          <Typography sx={{ fontSize: 14, color: 'text.muted', mt: 0.5 }}>{description}</Typography>
        ) : null}
      </Box>
      {actions ? <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>{actions}</Box> : null}
    </Box>
  );
}

export function Loading({ label = 'Loading' }) {
  return (
    <Box sx={{ display: 'flex', justifyContent: 'center', py: 6 }}>
      <CircularProgress aria-label={label} />
    </Box>
  );
}

/** A failed first load, with Retry. */
export function LoadError({ error, fallback, onRetry }) {
  return (
    <Alert
      severity="error"
      action={
        onRetry ? (
          <Button color="inherit" size="small" onClick={onRetry}>
            Retry
          </Button>
        ) : null
      }
    >
      {errorText(error, fallback)}
    </Alert>
  );
}

/** A dismissible result line (`{ ok, text }`) for the last action; announced politely. */
export function ActionMessage({ message, onClose }) {
  return (
    <Box aria-live="polite">
      {message ? (
        <Alert severity={message.ok ? 'success' : 'error'} onClose={onClose} sx={{ mb: 2 }}>
          {message.text}
        </Alert>
      ) : null}
    </Box>
  );
}

export function EmptyRow({ colSpan, children }) {
  return (
    <TableRow>
      <TableCell colSpan={colSpan} align="center">
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>{children}</Typography>
      </TableCell>
    </TableRow>
  );
}

/** A big number with a label, used by the system pane. */
export function StatCard({ label, value, detail }) {
  return (
    <Box sx={{ ...surfaceSx, p: 2.5 }}>
      <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{label}</Typography>
      <Typography sx={{ fontSize: 28, fontWeight: 600, lineHeight: 1.3 }}>{value}</Typography>
      {detail ? <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{detail}</Typography> : null}
    </Box>
  );
}

export const statGridSx = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 2 };

/** Shown in place of a section the user may not use. */
export function NoAccess({ title = 'No access', children }) {
  return (
    <Box role="alert" sx={{ ...surfaceSx, p: 4, textAlign: 'center' }}>
      <Typography component="h2" sx={{ fontSize: 18, fontWeight: 600 }}>
        {title}
      </Typography>
      <Typography sx={{ fontSize: 14, color: 'text.muted', mt: 1 }}>
        {children || 'You do not have permission to use this section. Ask an administrator for access.'}
      </Typography>
    </Box>
  );
}
