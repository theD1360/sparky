import React from 'react';
import { Alert, Avatar, Box, Button, CircularProgress, TableCell, TableRow, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { palettes } from '../../styles/tokens';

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
        alignItems: 'flex-end',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: 2,
        mb: 3,
      }}
    >
      <Box sx={{ minWidth: 0, maxWidth: 680, flex: '1 1 360px' }}>
        <Typography component="h2" sx={{ fontSize: 24, fontWeight: 600, letterSpacing: '-0.01em' }}>
          {title}
        </Typography>
        {description ? (
          <Typography sx={{ fontSize: 14, color: 'text.muted', mt: 0.75, lineHeight: 1.5 }}>{description}</Typography>
        ) : null}
      </Box>
      {actions ? <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>{actions}</Box> : null}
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

/** A big number with a label; `progress` (0–100) draws a thin bar under it. */
export function StatCard({ label, value, detail, progress }) {
  return (
    <Box sx={{ ...surfaceSx, p: 2 }}>
      <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{label}</Typography>
      <Typography sx={{ fontSize: 24, fontWeight: 600, lineHeight: 1.3, mt: 0.5 }}>{value}</Typography>
      {typeof progress === 'number' ? (
        <Box
          role="progressbar"
          aria-label={label}
          aria-valuenow={Math.round(progress)}
          aria-valuemin={0}
          aria-valuemax={100}
          sx={{ height: 4, borderRadius: 999, bgcolor: 'surface.selected', mt: 1.25, overflow: 'hidden' }}
        >
          <Box
            sx={{
              height: '100%',
              width: `${Math.min(100, Math.max(0, progress))}%`,
              bgcolor: progress > 85 ? 'error.main' : progress > 70 ? 'warning.main' : 'success.main',
            }}
          />
        </Box>
      ) : null}
      {detail ? <Typography sx={{ fontSize: 12, color: 'text.muted', mt: 0.75 }}>{detail}</Typography> : null}
    </Box>
  );
}

export const statGridSx = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 1.5 };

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

/** A card section: title, optional description and actions, then its content. */
export function SectionCard({ title, description, actions, children, sx, contentSx }) {
  return (
    <Box component="section" sx={{ ...surfaceSx, overflow: 'hidden', ...sx }}>
      {title || actions ? (
        <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 2, flexWrap: 'wrap', px: 2.5, pt: 2.25, pb: description ? 1.75 : 1.5 }}>
          <Box sx={{ flex: '1 1 240px', minWidth: 0 }}>
            {title ? (
              <Typography component="h3" sx={{ fontSize: 15, fontWeight: 600 }}>
                {title}
              </Typography>
            ) : null}
            {description ? (
              <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 0.5, lineHeight: 1.5 }}>{description}</Typography>
            ) : null}
          </Box>
          {actions ? <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>{actions}</Box> : null}
        </Box>
      ) : null}
      <Box sx={contentSx}>{children}</Box>
    </Box>
  );
}

/** A centred empty state with an icon, a line of explanation and an optional action. */
export function EmptyState({ icon: Icon, title, children, action }) {
  return (
    <Box sx={{ textAlign: 'center', px: 3, py: 5, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1 }}>
      {Icon ? (
        <Box
          sx={(theme) => ({
            width: 48,
            height: 48,
            borderRadius: 999,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'primary.main',
            bgcolor: alpha(theme.palette.primary.main, 0.12),
            mb: 0.5,
          })}
        >
          <Icon />
        </Box>
      ) : null}
      {title ? <Typography sx={{ fontSize: 15, fontWeight: 600 }}>{title}</Typography> : null}
      {children ? <Typography sx={{ fontSize: 13, color: 'text.muted', maxWidth: 420 }}>{children}</Typography> : null}
      {action ? <Box sx={{ mt: 1.5 }}>{action}</Box> : null}
    </Box>
  );
}

/** A small rounded label. `tone`: neutral | accent | info | success | danger. */
export function Pill({ tone = 'neutral', children, sx }) {
  return (
    <Box
      component="span"
      sx={(theme) => {
        const c = {
          accent: theme.palette.primary.main,
          info: (palettes[theme.palette.mode] || palettes.dark).brainDomain,
          success: theme.palette.success.main,
          danger: theme.palette.error.main,
        }[tone];
        return {
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.75,
          px: 1.25,
          py: 0.375,
          borderRadius: 999,
          fontSize: 12,
          fontWeight: 500,
          lineHeight: 1.5,
          whiteSpace: 'nowrap',
          color: c || 'text.secondary',
          bgcolor: c ? alpha(c, 0.14) : 'surface.selected',
          ...(typeof sx === 'function' ? sx(theme) : sx),
        };
      }}
    >
      {children}
    </Box>
  );
}

/** A coloured dot and a label, for statuses. `tone`: success | danger | warning | neutral. */
export function StatusDot({ tone = 'neutral', children }) {
  const color = { success: 'success.main', danger: 'error.main', warning: 'warning.main' }[tone] || 'text.muted';
  return (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, color: 'text.secondary', fontSize: 14 }}>
      <Box component="span" aria-hidden="true" sx={{ width: 8, height: 8, borderRadius: 999, bgcolor: color, flex: 'none' }} />
      {children}
    </Box>
  );
}

const initials = (name = '') =>
  name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase() || '?';

/** A round avatar with the name's initials. */
export function NameAvatar({ name, size = 34 }) {
  return (
    <Avatar
      aria-hidden="true"
      sx={(theme) => ({
        width: size,
        height: size,
        fontSize: Math.round(size * 0.38),
        fontWeight: 600,
        color: 'primary.main',
        bgcolor: alpha(theme.palette.primary.main, 0.14),
      })}
    >
      {initials(name)}
    </Avatar>
  );
}

/** Name over a muted second line (email, description), with an avatar. */
export function PersonCell({ name, detail, suffix }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
      <NameAvatar name={name} />
      <Box sx={{ minWidth: 0 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 500 }} noWrap>
          {name}
          {suffix ? (
            <Box component="span" sx={{ color: 'text.muted', fontWeight: 400 }}>
              {' '}
              · {suffix}
            </Box>
          ) : null}
        </Typography>
        {detail ? (
          <Typography sx={{ fontSize: 13, color: 'text.muted' }} noWrap>
            {detail}
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

/** The filter/search strip at the top of a table surface. */
export const toolbarSx = {
  display: 'flex',
  gap: 1,
  p: 1.5,
  flexWrap: 'wrap',
  alignItems: 'center',
  borderBottom: 1,
  borderColor: 'border.default',
};

/** Table head cells: small, muted. Spread into a TableHead's sx. */
export const tableHeadSx = {
  '& .MuiTableCell-head': { fontSize: 12, fontWeight: 500, color: 'text.muted', py: 1.25, borderColor: 'border.default' },
  '& .MuiTableBody-root .MuiTableRow-root:hover': { bgcolor: 'surface.hover' },
};
