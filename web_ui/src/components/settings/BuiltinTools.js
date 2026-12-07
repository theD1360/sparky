import React, { useState } from 'react';
import { Box, ButtonBase, Collapse, Typography } from '@mui/material';
import { ExpandMore as ExpandMoreIcon } from '@mui/icons-material';
import ToolList, { toolCount } from './ToolList';

/** A single collapsible row listing Sparky's own tools. */
export default function BuiltinTools({ tools }) {
  const [open, setOpen] = useState(false);
  return (
    <Box sx={{ borderBottom: 1, borderColor: 'border.default' }}>
      <ButtonBase
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1.5,
          width: '100%',
          py: 1.5,
          borderRadius: 1,
          '&:hover': { bgcolor: 'surface.hover' },
          '&.Mui-focusVisible': { outline: 2, outlineStyle: 'solid', outlineColor: 'text.primary' },
        }}
      >
        <Typography sx={{ flex: 1, textAlign: 'left', fontSize: 15, fontWeight: 500 }}>
          Sparky's own tools
        </Typography>
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{toolCount(tools.length)}</Typography>
        <ExpandMoreIcon
          fontSize="small"
          sx={{ color: 'text.muted', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 150ms' }}
        />
      </ButtonBase>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ pl: 1, pb: 1.5 }}>
          <ToolList tools={tools} label="Sparky's own tools" />
        </Box>
      </Collapse>
    </Box>
  );
}
