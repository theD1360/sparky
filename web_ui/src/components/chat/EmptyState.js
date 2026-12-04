import React from 'react';
import { Box, Button } from '@mui/material';

export const SUGGESTIONS = [
  { id: 'research', label: 'Research a topic with sources' },
  { id: 'file', label: 'Review a file in the workspace', text: 'Review this file in the workspace and point out problems: ' },
  { id: 'task', label: 'Run a background task', text: 'Run this as a background task and report back when it is done: ' },
  { id: 'memory', label: 'Search what Sparky knows', text: 'Search what you know about ' },
];

/** Heading shown above the centred composer on a new chat. */
export function EmptyHeading() {
  return (
    <Box
      component="h1"
      sx={{
        m: 0,
        mb: 3,
        px: 1,
        textAlign: 'center',
        fontSize: { xs: 26, sm: 32 },
        fontWeight: 500,
        letterSpacing: '-0.02em',
        lineHeight: 1.25,
        color: 'text.primary',
      }}
    >
      What are we working on?
    </Box>
  );
}

/** Suggestion pills shown below the composer on a new chat. */
export function Suggestions({ onPick }) {
  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 1, mt: 2.5 }}>
      {SUGGESTIONS.map((s) => (
        <Button key={s.id} variant="outlined" onClick={() => onPick(s)} sx={{ fontWeight: 400 }}>
          {s.label}
        </Button>
      ))}
    </Box>
  );
}
