import React from 'react';
import { Box } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { DescriptionOutlined as DocIcon } from '@mui/icons-material';
import { palettes } from '../../styles/tokens';

export const extOf = (name) => {
  const m = /\.([A-Za-z0-9]{1,5})$/.exec(name || '');
  return m ? m[1].toUpperCase() : '';
};

const IMAGE_EXT = new Set(['PNG', 'JPG', 'JPEG', 'GIF', 'WEBP', 'SVG']);

/** The theme colour for a file type: PDF red, images secondary, everything else the info tone. */
const toneFor = (ext, theme) => {
  if (ext === 'PDF') return theme.palette.error.main;
  if (IMAGE_EXT.has(ext)) return theme.palette.secondary.main;
  return (palettes[theme.palette.mode] || palettes.dark).brainDomain;
};

/** 36px rounded tile with the file's extension (or a document icon when it has none), tinted by file type. */
export default function FileTile({ name }) {
  const ext = extOf(name);
  return (
    <Box
      aria-hidden="true"
      sx={(theme) => ({
        width: 36,
        height: 36,
        flexShrink: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        borderRadius: '8px',
        bgcolor: alpha(toneFor(ext, theme), 0.14),
        color: toneFor(ext, theme),
        fontSize: ext.length > 3 ? 8.5 : 10,
        fontWeight: 700,
        letterSpacing: 0.2,
      })}
    >
      {ext || <DocIcon sx={{ fontSize: 18 }} />}
    </Box>
  );
}
