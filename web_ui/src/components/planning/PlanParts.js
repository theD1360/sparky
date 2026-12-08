import React from 'react';
import Markdown from '../chat/Markdown';
import { Box, Chip, CircularProgress } from '@mui/material';
import {
  Check as CheckIcon,
  RadioButtonUnchecked as PendingIcon,
  RemoveCircleOutline as SkippedIcon,
} from '@mui/icons-material';

export const PLAN_STATUS_LABEL = {
  draft: 'Draft',
  approved: 'Approved',
  in_progress: 'In progress',
  done: 'Done',
  abandoned: 'Abandoned',
  superseded: 'Superseded',
};

const STEP_LABEL = { pending: 'Pending', in_progress: 'In progress', completed: 'Completed', skipped: 'Skipped' };

const STATUS_COLOR = { draft: 'warning', approved: 'info', in_progress: 'primary', done: 'success', abandoned: 'default', superseded: 'default' };

export const planStatusLabel = (status) => PLAN_STATUS_LABEL[status] || 'Draft';

/** Whether a plan can be run: approved, or already running (it can be picked up again). */
export const isRunnable = (plan) => Boolean(plan) && (plan.status === 'approved' || plan.status === 'in_progress');

export function PlanStatusChip({ status }) {
  return <Chip size="small" variant="outlined" color={STATUS_COLOR[status] || 'default'} label={planStatusLabel(status)} />;
}

const STEP_ICON = {
  completed: <CheckIcon sx={{ fontSize: 16, color: 'success.main' }} titleAccess={STEP_LABEL.completed} />,
  in_progress: <CircularProgress size={14} thickness={5} aria-label={STEP_LABEL.in_progress} />,
  pending: <PendingIcon sx={{ fontSize: 16, color: 'text.muted' }} titleAccess={STEP_LABEL.pending} />,
  skipped: <SkippedIcon sx={{ fontSize: 16, color: 'text.muted' }} titleAccess={STEP_LABEL.skipped} />,
};

/**
 * The numbered steps of a plan with their status. Step text is model output: it is rendered with the safe
 * chat Markdown (no raw HTML), so inline code and `[file §n]` citations read as they do in answers. Notes
 * stay plain text.
 */
export function PlanSteps({ steps, showNotes = false, label = 'Plan steps' }) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  return (
    <Box component="ol" aria-label={label} sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {steps.map((step, index) => {
        const done = step.status === 'completed' || step.status === 'skipped';
        return (
          <Box component="li" key={step.id || index} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, minWidth: 0 }}>
            <Box component="span" sx={{ display: 'flex', alignItems: 'center', height: 22, flexShrink: 0 }}>
              {STEP_ICON[step.status] || STEP_ICON.pending}
            </Box>
            <Box sx={{ minWidth: 0 }}>
              <Box
                sx={{
                  display: 'flex',
                  gap: 0.5,
                  fontSize: 14,
                  lineHeight: '22px',
                  overflowWrap: 'anywhere',
                  color: done ? 'text.muted' : 'text.primary',
                  textDecoration: step.status === 'completed' ? 'line-through' : 'none',
                  '& p': { m: 0, fontSize: 'inherit', lineHeight: 'inherit', color: 'inherit' },
                }}
              >
                <Box component="span" sx={{ flexShrink: 0 }}>{`${index + 1}.`}</Box>
                <Box sx={{ minWidth: 0 }}>
                  <Markdown citations>{step.text}</Markdown>
                </Box>
              </Box>
              {showNotes && step.note && (
                <Box sx={{ fontSize: 12.5, color: 'text.muted', overflowWrap: 'anywhere' }}>{step.note}</Box>
              )}
            </Box>
          </Box>
        );
      })}
    </Box>
  );
}
