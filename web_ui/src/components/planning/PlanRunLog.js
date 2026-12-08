import React, { useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, ButtonBase, Typography } from '@mui/material';
import { ExpandMore as ExpandIcon } from '@mui/icons-material';

const formatWhen = (value) => {
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? ''
    : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
};

const STATUS_TEXT = { completed: 'completed', skipped: 'skipped', in_progress: 'in progress' };

/**
 * The run log of a plan: the notes Sparky recorded while it ran it (newest first), in a collapsible list. Each
 * entry shows the time, the step, the note and a link to the chat it was written in. Notes are model text and
 * are rendered as plain text only: never as Markdown or HTML.
 */
export default function PlanRunLog({ log }) {
  const [open, setOpen] = useState(false);
  const entries = Array.isArray(log) ? log : [];
  if (entries.length === 0) return null;
  return (
    <Box>
      <ButtonBase
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls="plan-run-log"
        sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.75, borderRadius: 1 }}
      >
        <ExpandIcon sx={{ fontSize: 18, transform: open ? 'none' : 'rotate(-90deg)', transition: 'transform 120ms' }} />
        <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600 }}>
          {`Run log (${entries.length})`}
        </Typography>
      </ButtonBase>
      {open && (
        <Box
          id="plan-run-log"
          component="ul"
          aria-label="Run log"
          sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1 }}
        >
          {entries.map((e, i) => (
            <Box component="li" key={`${e.at}-${e.step_id}-${i}`} sx={{ fontSize: 13.5, overflowWrap: 'anywhere' }}>
              <Box sx={{ color: 'text.muted', fontSize: 12.5 }}>
                {[
                  formatWhen(e.at),
                  e.step ? `${e.step_id}: ${e.step}` : e.step_id,
                  STATUS_TEXT[e.status],
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </Box>
              <Box>{e.note}</Box>
              {e.chat_id && (
                <RouterLink to={`/chat/${encodeURIComponent(e.chat_id)}`} aria-label={`Open the chat of ${e.step_id} note`}>
                  Open chat
                </RouterLink>
              )}
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
}
