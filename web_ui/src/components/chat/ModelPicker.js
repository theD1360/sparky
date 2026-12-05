import React, { useMemo, useRef, useState } from 'react';
import { Box, Button, IconButton, InputAdornment, List, ListItemButton, Popover, TextField, Tooltip, useMediaQuery } from '@mui/material';
import {
  AutoAwesomeOutlined as ModelIcon,
  ExpandMore as ExpandMoreIcon,
  Check as CheckIcon,
  Search as SearchIcon,
} from '@mui/icons-material';

const MAX_VISIBLE = 100;

/**
 * Compact model picker: a text button with the current model (an icon button on phones, where the
 * name would be cut to a few letters) that opens a searchable list.
 * Only the filtered list (first 100 matches) is rendered, since providers can expose 600+ models.
 */
function ModelPicker({ models, value, onChange, disabled, onPicked }) {
  const iconOnly = useMediaQuery((theme) => theme.breakpoints.down('sm'));
  const [anchor, setAnchor] = useState(null);
  const [query, setQuery] = useState('');
  // Set when an option is chosen (not on Escape / click-away) so onPicked fires once the popover has exited.
  const pickedRef = useRef(false);

  const current = models.find((m) => m.id === value);
  const label = (current && (current.display_name || current.id)) || value || 'Model';

  const { visible, total } = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matches = q
      ? models.filter((m) => `${m.display_name || ''} ${m.id}`.toLowerCase().includes(q))
      : models;
    return { visible: matches.slice(0, MAX_VISIBLE), total: matches.length };
  }, [models, query]);

  const close = () => {
    setAnchor(null);
    setQuery('');
  };

  const button = iconOnly ? (
    <Tooltip title={label}>
      <span>
        <IconButton
          aria-label={`Model: ${label}`}
          aria-haspopup="listbox"
          aria-expanded={Boolean(anchor)}
          disabled={disabled}
          onClick={(e) => setAnchor(e.currentTarget)}
        >
          <ModelIcon />
        </IconButton>
      </span>
    </Tooltip>
  ) : (
    <Button
      size="small"
      aria-label={`Model: ${label}`}
      aria-haspopup="listbox"
      aria-expanded={Boolean(anchor)}
      disabled={disabled}
      onClick={(e) => setAnchor(e.currentTarget)}
      endIcon={<ExpandMoreIcon sx={{ fontSize: 16 }} />}
      sx={{
        color: 'text.muted',
        fontWeight: 400,
        fontSize: 14,
        px: 1.25,
        maxWidth: { xs: 140, sm: 240 },
        '& .label': { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
      }}
    >
      <span className="label">{label}</span>
    </Button>
  );

  return (
    <>
      {button}
      <Popover
        open={Boolean(anchor)}
        anchorEl={anchor}
        onClose={close}
        anchorOrigin={{ vertical: 'top', horizontal: 'right' }}
        transformOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        slotProps={{
          paper: { sx: { width: 320, maxWidth: 'calc(100vw - 32px)' } },
          // Must run after the exit: MUI's focus trap restores focus to the trigger on unmount and would
          // override an earlier focus call.
          transition: {
            onExited: () => {
              if (!pickedRef.current) return;
              pickedRef.current = false;
              if (onPicked) onPicked();
            },
          },
        }}
      >
        <Box sx={{ p: 1 }}>
          <TextField
            autoFocus
            fullWidth
            size="small"
            placeholder="Search models"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            inputProps={{ 'aria-label': 'Search models' }}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon fontSize="small" />
                </InputAdornment>
              ),
            }}
          />
        </Box>
        <List role="listbox" aria-label="Models" sx={{ maxHeight: 320, overflowY: 'auto', px: 0.5, pt: 0, pb: 0.5 }}>
          {visible.map((m) => (
            <ListItemButton
              key={m.id}
              role="option"
              aria-selected={m.id === value}
              selected={m.id === value}
              onClick={() => {
                pickedRef.current = true;
                close();
                onChange(m.id);
              }}
              sx={{ minHeight: 44, gap: 1, justifyContent: 'space-between' }}
            >
              <Box component="span" sx={{ fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {m.display_name || m.id}
              </Box>
              {m.id === value && <CheckIcon sx={{ fontSize: 16, flexShrink: 0 }} />}
            </ListItemButton>
          ))}
          {visible.length === 0 && (
            <Box sx={{ px: 1.5, py: 1.5, fontSize: 13, color: 'text.muted' }}>No models match.</Box>
          )}
          {total > MAX_VISIBLE && (
            <Box sx={{ px: 1.5, py: 1, fontSize: 12, color: 'text.muted' }}>
              Showing the first {MAX_VISIBLE} of {total}. Type to narrow the list.
            </Box>
          )}
        </List>
      </Popover>
    </>
  );
}

export default ModelPicker;
