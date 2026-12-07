import React from 'react';
import { Box, ButtonBase, Typography } from '@mui/material';
import { InfoOutlined as InfoIcon } from '@mui/icons-material';
import { NAMESPACES, namespaceColor, typeColor, typeLabel } from '../../utils/brain';

const diamond = (color, extra = {}) => ({ width: 8, height: 8, bgcolor: color, flexShrink: 0, transform: 'rotate(45deg)', ...extra });

const cube = (color, extra = {}) => ({ width: 8, height: 8, bgcolor: color, flexShrink: 0, borderRadius: '1px', ...extra });

const swatch = (color, extra = {}) => ({ width: 10, height: 10, borderRadius: '50%', bgcolor: color, flexShrink: 0, ...extra });

const isDocument = (t) => t === 'document';

/**
 * Colour key: one row per namespace with its type shades, plus how pending items and links look.
 * A small "Legend" button sits in the bottom-left corner of the map; the panel opens above it and never
 * grows taller than the map (it scrolls inside). Place it in a `position: relative` map container.
 */
function BrainLegend({ palette, typesByNamespace, open, onToggle }) {
  const hasDocuments = Object.values(typesByNamespace || {}).some((list) => list.some(isDocument));
  return (
    <Box sx={{ position: 'absolute', left: 12, bottom: 12, zIndex: 2, maxHeight: 'calc(100% - 24px)', maxWidth: 'calc(100% - 24px)', display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, pointerEvents: 'none' }}>
      {open && (
        <Box
          component="aside"
          id="brain-legend-panel"
          aria-label="Legend"
          sx={{ pointerEvents: 'auto', minHeight: 0, overflowY: 'auto', bgcolor: 'surface.raised', border: 1, borderColor: 'border.default', borderRadius: '14px', p: 1.5, display: 'flex', flexDirection: 'column', gap: 1, maxWidth: 240 }}
        >
          <LegendBody palette={palette} typesByNamespace={typesByNamespace} hasDocuments={hasDocuments} />
        </Box>
      )}
      <ButtonBase
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={open ? 'brain-legend-panel' : undefined}
        sx={{ pointerEvents: 'auto', flexShrink: 0, gap: 0.75, px: 1.25, py: 0.5, minHeight: 32, borderRadius: '999px', bgcolor: 'surface.raised', border: 1, borderColor: 'border.default', fontSize: 12, color: 'text.primary', '&:hover': { bgcolor: 'surface.hover' } }}
      >
        <InfoIcon aria-hidden="true" sx={{ fontSize: 16 }} />
        Legend
      </ButtonBase>
    </Box>
  );
}

function LegendBody({ palette, typesByNamespace, hasDocuments }) {
  return (
    <>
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
                      sx={
                        String(t).startsWith('entity:')
                          ? diamond(typeColor(ns.id, t, palette), { width: 7, height: 7 })
                          : isDocument(t)
                            ? cube(typeColor(ns.id, t, palette), { width: 7, height: 7 })
                            : swatch(typeColor(ns.id, t, palette), { width: 7, height: 7 })
                      }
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
        {hasDocuments && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Box aria-hidden="true" sx={cube(palette && palette.document ? palette.document : 'currentColor')} />
            <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Cube: a document you gave Sparky</Typography>
          </Box>
        )}
        <Typography sx={{ fontSize: 11, color: 'text.muted' }}>Bigger means stronger.</Typography>
      </Box>
    </>
  );
}

export default BrainLegend;
