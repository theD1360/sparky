import React from 'react';
import { Box, Typography } from '@mui/material';
import { NAMESPACES, namespaceColor, typeColor, typeLabel } from '../../utils/brain';

const diamond = (color, extra = {}) => ({ width: 8, height: 8, bgcolor: color, flexShrink: 0, transform: 'rotate(45deg)', ...extra });

const swatch = (color, extra = {}) => ({ width: 10, height: 10, borderRadius: '50%', bgcolor: color, flexShrink: 0, ...extra });

/** Colour key: one row per namespace with its type shades, plus how pending items and links look. */
function BrainLegend({ palette, typesByNamespace }) {
  return (
    <Box
      component="aside"
      aria-label="Legend"
      sx={{ bgcolor: 'surface.raised', border: 1, borderColor: 'border.default', borderRadius: '14px', p: 1.5, display: 'flex', flexDirection: 'column', gap: 1, maxWidth: 240 }}
    >
      {NAMESPACES.map((ns) => {
        const types = (typesByNamespace && typesByNamespace[ns.id]) || [];
        return (
          <Box key={ns.id}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Box aria-hidden="true" sx={swatch(namespaceColor(ns.id, palette))} />
              <Typography sx={{ fontSize: 12, fontWeight: 600 }}>{ns.label}</Typography>
            </Box>
            {types.length > 0 && (
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: '2px 10px', pl: 2.25, mt: 0.25 }}>
                {types.map((t) => (
                  <Box key={t} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                    <Box
                      aria-hidden="true"
                      sx={String(t).startsWith('entity:') ? diamond(typeColor(ns.id, t, palette), { width: 7, height: 7 }) : swatch(typeColor(ns.id, t, palette), { width: 7, height: 7 })}
                    />
                    <Typography sx={{ fontSize: 11, color: 'text.muted' }}>{typeLabel(t)}</Typography>
                  </Box>
                ))}
              </Box>
            )}
          </Box>
        );
      })}
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, borderTop: 1, borderColor: 'border.default', pt: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Box aria-hidden="true" sx={swatch('transparent', { border: '1.5px dashed', borderColor: 'text.muted' })} />
          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Hollow: waiting for confirmation</Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Box aria-hidden="true" sx={{ width: 10, height: 0, borderTop: '2px solid', borderColor: 'text.muted', flexShrink: 0 }} />
          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Solid line: a stated relation</Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Box aria-hidden="true" sx={{ width: 10, height: 0, borderTop: '1px solid', borderColor: 'border.strong', flexShrink: 0 }} />
          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Faint line: similar meaning</Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Box aria-hidden="true" sx={diamond(palette && palette.entity ? palette.entity : 'currentColor')} />
          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Diamond: a person, project or thing notes are about</Typography>
        </Box>
        <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Bigger means stronger.</Typography>
      </Box>
    </Box>
  );
}

export default BrainLegend;
