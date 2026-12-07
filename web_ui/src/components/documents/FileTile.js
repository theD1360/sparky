import React from 'react';
import { Box } from '@mui/material';
import { DescriptionOutlined as DocIcon } from '@mui/icons-material';

export const extOf = (name) => {
  const m = /\.([A-Za-z0-9]{1,5})$/.exec(name || '');
  return m ? m[1].toUpperCase() : '';
};

/** 32px rounded tile with the file's extension (or a document icon when it has none). */
export default function FileTile({ name }) {
  const ext = extOf(name);
  return (
    <Box
      aria-hidden="true"
      sx={{
        width: 32,
        height: 32,
        flexShrink: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        borderRadius: '8px',
        bgcolor: 'surface.hover',
        color: 'text.muted',
        fontSize: ext.length > 3 ? 8.5 : 10,
        fontWeight: 700,
        letterSpacing: 0.2,
      }}
    >
      {ext || <DocIcon sx={{ fontSize: 18 }} />}
    </Box>
  );
}
