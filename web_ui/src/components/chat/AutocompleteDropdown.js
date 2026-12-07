import React, { useEffect, useRef } from 'react';
import { Box } from '@mui/material';

/**
 * Slash-command / resource popup, anchored above the composer (the parent must be
 * `position: relative`). Rendered as a listbox; the input keeps keyboard focus and points at the
 * active option with aria-activedescendant (combobox pattern, wired in Composer).
 */
const AutocompleteDropdown = React.memo(function AutocompleteDropdown({ id, items, selectedIndex, onSelect, type }) {
  const listRef = useRef(null);

  useEffect(() => {
    if (listRef.current && selectedIndex >= 0) {
      const el = listRef.current.children[selectedIndex];
      if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
    }
  }, [selectedIndex]);

  if (!items || items.length === 0) return null;

  const labelOf = (item) => (type === 'prompt' ? `/${item.name}` : type === 'resource' ? `@${item.uri}` : item.name || item.uri);

  return (
    <Box
      ref={listRef}
      id={id}
      role="listbox"
      aria-label={type === 'prompt' ? 'Commands' : 'Resources'}
      sx={{
        position: 'absolute',
        left: 0,
        right: 0,
        bottom: 'calc(100% + 8px)',
        maxHeight: 280,
        overflowY: 'auto',
        bgcolor: 'surface.paper',
        border: '1px solid',
        borderColor: 'border.default',
        borderRadius: '14px',
        p: 0.5,
        zIndex: 20,
      }}
    >
      {items.map((item, index) => (
        <Box
          key={`${labelOf(item)}-${index}`}
          id={`${id}-option-${index}`}
          role="option"
          aria-selected={index === selectedIndex}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => onSelect(item)}
          sx={{
            minHeight: 44,
            px: 1.5,
            py: 0.75,
            borderRadius: '10px',
            cursor: 'pointer',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            bgcolor: index === selectedIndex ? 'surface.selected' : 'transparent',
            '&:hover': { bgcolor: 'surface.hover' },
          }}
        >
          <Box component="span" sx={{ fontFamily: 'var(--sp-font-mono)', fontSize: 13, color: 'text.primary' }}>
            {labelOf(item)}
            {item.kind === 'skill' ? (
              <Box component="span" sx={{ ml: 1, fontFamily: 'var(--sp-font-sans)', fontSize: 11, color: 'text.muted' }}>
                skill
              </Box>
            ) : null}
          </Box>
          {item.description ? (
            <Box
              component="span"
              sx={{ fontSize: 12, color: 'text.muted', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
            >
              {item.description}
            </Box>
          ) : null}
        </Box>
      ))}
    </Box>
  );
});

export default AutocompleteDropdown;
