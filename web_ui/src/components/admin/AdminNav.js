import React from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { Box, List, ListItemButton, ListItemText, MenuItem, TextField, useMediaQuery } from '@mui/material';

/**
 * The section menu: a list on the left on wide screens, a select on narrow ones.
 * `sections` are the ones the user may see.
 */
export default function AdminNav({ sections }) {
  const narrow = useMediaQuery((theme) => theme.breakpoints.down('md'));
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const current = sections.find((s) => pathname === `/admin/${s.path}` || pathname.startsWith(`/admin/${s.path}/`));

  if (narrow) {
    return (
      <TextField
        select
        size="small"
        label="Section"
        value={current ? current.path : ''}
        onChange={(e) => navigate(`/admin/${e.target.value}`)}
        fullWidth
        sx={{ mb: 2 }}
      >
        {sections.map((s) => (
          <MenuItem key={s.path} value={s.path}>
            {s.label}
          </MenuItem>
        ))}
      </TextField>
    );
  }

  return (
    <Box component="nav" aria-label="Admin sections" sx={{ width: 220, flex: 'none' }}>
      <List disablePadding sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
        {sections.map((s) => (
          <ListItemButton
            key={s.path}
            component={NavLink}
            to={`/admin/${s.path}`}
            selected={current === s}
            aria-current={current === s ? 'page' : undefined}
            sx={{ borderRadius: '10px' }}
          >
            <ListItemText primary={s.label} slotProps={{ primary: { sx: { fontSize: 14, fontWeight: current === s ? 600 : 500 } } }} />
          </ListItemButton>
        ))}
      </List>
    </Box>
  );
}
