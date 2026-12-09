import React from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { Box, List, ListItemButton, ListItemIcon, ListItemText, ListSubheader, MenuItem, TextField, useMediaQuery } from '@mui/material';
import { ADMIN_GROUPS } from './adminSections';

/** The section the path is on, if any. */
export const currentSection = (sections, pathname) =>
  sections.find((s) => pathname === `/admin/${s.path}` || pathname.startsWith(`/admin/${s.path}/`));

/**
 * The section menu: a grouped list with icons on the left on wide screens, a select on narrow ones.
 * `sections` are the ones the user may see.
 */
export default function AdminNav({ sections }) {
  const narrow = useMediaQuery((theme) => theme.breakpoints.down('md'));
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const current = currentSection(sections, pathname);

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

  const groups = ADMIN_GROUPS.map((g) => ({ name: g, items: sections.filter((s) => s.group === g) })).filter(
    (g) => g.items.length > 0
  );

  return (
    <Box
      component="nav"
      aria-label="Admin sections"
      sx={{
        width: 248,
        flex: 'none',
        alignSelf: 'stretch',
        bgcolor: 'surface.sidebar',
        borderRight: 1,
        borderColor: 'border.default',
        px: 1.5,
        py: 2.5,
        display: 'flex',
        flexDirection: 'column',
        gap: 2.5,
      }}
    >
      {groups.map((g) => (
        <List
          key={g.name}
          disablePadding
          aria-labelledby={`admin-group-${g.name}`}
          subheader={
            <ListSubheader
              id={`admin-group-${g.name}`}
              disableSticky
              sx={{
                bgcolor: 'transparent',
                lineHeight: 1.6,
                px: 1.5,
                pb: 0.75,
                fontSize: 11,
                fontWeight: 600,
                letterSpacing: '0.06em',
                textTransform: 'uppercase',
                color: 'text.muted',
              }}
            >
              {g.name}
            </ListSubheader>
          }
          sx={{ display: 'flex', flexDirection: 'column', gap: 0.25 }}
        >
          {g.items.map((s) => {
            const selected = current === s;
            const Icon = s.Icon;
            return (
              <ListItemButton
                key={s.path}
                component={NavLink}
                to={`/admin/${s.path}`}
                selected={selected}
                aria-current={selected ? 'page' : undefined}
                sx={{ borderRadius: '10px', py: 0.875, px: 1.5, gap: 1.25 }}
              >
                {Icon ? (
                  <ListItemIcon sx={{ minWidth: 0, color: selected ? 'text.primary' : 'text.muted' }}>
                    <Icon sx={{ fontSize: 18 }} />
                  </ListItemIcon>
                ) : null}
                <ListItemText
                  primary={s.label}
                  slotProps={{
                    primary: { sx: { fontSize: 14, fontWeight: selected ? 600 : 500, color: selected ? 'text.primary' : 'text.secondary' } },
                  }}
                />
              </ListItemButton>
            );
          })}
        </List>
      ))}
    </Box>
  );
}
