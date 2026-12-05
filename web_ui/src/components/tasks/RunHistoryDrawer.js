import React from 'react';
import { Alert, Box, Button, Drawer, IconButton, Skeleton, Typography } from '@mui/material';
import { Close as CloseIcon } from '@mui/icons-material';
import StatusChip from './StatusChip';
import { formatDateTime } from './format';
import { useScheduledTaskRuns } from '../../query/hooks/useScheduledTasks';

const TRIGGER_LABELS = { scheduled: 'Scheduled', manual: 'Run now', mcp: 'From an app', agent: 'From Sparky' };

/** Right-hand drawer with the recent runs of one task; each run links to its chat. */
function RunHistoryDrawer({ task, onClose, onOpenChat }) {
  const { runs, isPending, isError, error, refetch } = useScheduledTaskRuns(task ? task.id : null);
  const title = task ? `History: ${task.name}` : 'History';
  return (
    <Drawer
      anchor="right"
      open={Boolean(task)}
      onClose={onClose}
      slotProps={{ paper: { 'aria-labelledby': 'run-history-title', sx: { width: 420, maxWidth: '100vw', p: 2, boxSizing: 'border-box' } } }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1 }}>
        <Typography id="run-history-title" component="h2" sx={{ fontSize: 17, fontWeight: 600, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {title}
        </Typography>
        <IconButton aria-label="Close history" onClick={onClose}><CloseIcon /></IconButton>
      </Box>
      {isPending && task && (
        <Box aria-busy="true" aria-label="Loading runs">
          {[0, 1, 2].map((i) => <Skeleton key={i} variant="rounded" height={64} sx={{ mb: 1 }} />)}
        </Box>
      )}
      {isError && (
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
          {(error && (error.detail || error.message)) || 'Could not load runs.'}
        </Alert>
      )}
      {!isPending && !isError && runs.length === 0 && (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>No runs yet. Use Run now to try the task.</Typography>
      )}
      <Box component="ul" aria-label="Runs" sx={{ m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1, overflowY: 'auto' }}>
        {runs.map((run) => (
          <Box key={run.id} component="li" sx={{ listStyle: 'none', p: 1.5, border: 1, borderColor: 'border.default', borderRadius: '10px', display: 'flex', flexDirection: 'column', gap: 0.75 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, flexWrap: 'wrap' }}>
              <Typography sx={{ fontSize: 14 }}>
                {formatDateTime(run.started_at || run.scheduled_for) || 'Waiting to start'}
              </Typography>
              <StatusChip status={run.status} attempt={run.attempt} />
            </Box>
            <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{TRIGGER_LABELS[run.trigger] || run.trigger}</Typography>
            {run.error && (
              <Typography sx={{ fontSize: 13, color: 'error.main', overflowWrap: 'anywhere' }}>{run.error}</Typography>
            )}
            {run.chat_id && (
              <Box>
                <Button size="small" variant="outlined" onClick={() => onOpenChat(run.chat_id)}>Open chat</Button>
              </Box>
            )}
          </Box>
        ))}
      </Box>
    </Drawer>
  );
}

export default RunHistoryDrawer;
