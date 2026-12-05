import React from 'react';
import { Box, Button, Typography } from '@mui/material';
import { EXAMPLE_TASKS } from './scheduleModel';

/** No tasks yet: what they are, and three examples that prefill the new-task dialog. */
function TaskEmptyState({ onCreate, onPickExample }) {
  return (
    <Box sx={{ py: { xs: 3, sm: 6 }, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2, textAlign: 'center' }}>
      <Box>
        <Typography component="h2" sx={{ fontSize: 18, fontWeight: 500 }}>
          No scheduled tasks yet
        </Typography>
        <Typography sx={{ fontSize: 14, color: 'text.muted', mt: 0.5, maxWidth: 460 }}>
          Sparky can run a prompt for you on a schedule and leave the result in a chat. Start from an example or
          write your own.
        </Typography>
      </Box>
      <Box component="ul" aria-label="Examples" sx={{ m: 0, p: 0, width: '100%', maxWidth: 520, display: 'flex', flexDirection: 'column', gap: 1 }}>
        {EXAMPLE_TASKS.map((example) => (
          <Box component="li" key={example.id} sx={{ listStyle: 'none' }}>
            <Button
              variant="outlined"
              fullWidth
              onClick={() => onPickExample(example)}
              sx={{ justifyContent: 'flex-start', textAlign: 'left', flexDirection: 'column', alignItems: 'flex-start', py: 1, fontWeight: 400, borderRadius: '14px' }}
            >
              <Box component="span" sx={{ fontSize: 14, fontWeight: 500 }}>{example.name}</Box>
              <Box component="span" sx={{ fontSize: 12, color: 'text.muted' }}>{example.description}</Box>
            </Button>
          </Box>
        ))}
      </Box>
      <Button variant="contained" onClick={onCreate}>New task</Button>
    </Box>
  );
}

export default TaskEmptyState;
