import React from 'react';
import { Chip, CircularProgress } from '@mui/material';
import { STATUS_LABELS } from '../../utils/taskRuns';

const COLORS = { succeeded: 'success', failed: 'error', timed_out: 'error', skipped: 'default', queued: 'default', running: 'default' };

/** A run status as a small outlined chip. `status` null renders "Not run yet". */
function StatusChip({ status, attempt, sx }) {
  const retrying = status === 'queued' && attempt > 1;
  const label = retrying ? 'Retrying' : status ? STATUS_LABELS[status] || status : 'Not run yet';
  const active = status === 'running' || status === 'queued';
  return (
    <Chip
      size="small"
      variant="outlined"
      color={COLORS[status] || 'default'}
      label={label}
      icon={active ? <CircularProgress size={12} thickness={5} aria-hidden="true" /> : undefined}
      sx={{ height: 24, fontSize: 12, ...sx }}
    />
  );
}

export default StatusChip;
