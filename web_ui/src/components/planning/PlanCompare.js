import React from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Skeleton, Typography } from '@mui/material';
import Markdown from '../chat/Markdown';
import { usePlan } from '../../query/hooks/usePlans';

const FIELDS = [
  { name: 'title', label: 'Title' },
  { name: 'goal', label: 'Goal' },
  { name: 'approach', label: 'Approach' },
  { name: 'risks', label: 'Risks' },
  { name: 'success_criteria', label: 'Success criteria' },
];

const norm = (text) => String(text || '').split(/\s+/).filter(Boolean).join(' ');

/**
 * What differs between two versions of a plan: the text fields that changed, and the steps matched by id
 * (`added`, `removed`, `changed` with the old wording, `same`). Steps keep the order of the newer version; removed ones
 * come last.
 */
export function diffPlans(before, after) {
  const fields = FIELDS.filter(({ name }) => norm(before[name]) !== norm(after[name])).map(({ name, label }) => ({
    name,
    label,
    before: before[name] || '',
    after: after[name] || '',
  }));
  const oldSteps = Array.isArray(before.steps) ? before.steps : [];
  const newSteps = Array.isArray(after.steps) ? after.steps : [];
  const oldById = new Map(oldSteps.map((s) => [s.id, s]));
  const kept = new Set(newSteps.map((s) => s.id));
  const steps = newSteps.map((s) => {
    const old = oldById.get(s.id);
    if (!old) return { kind: 'added', id: s.id, text: s.text };
    if (norm(old.text) !== norm(s.text)) return { kind: 'changed', id: s.id, text: s.text, was: old.text };
    return { kind: 'same', id: s.id, text: s.text };
  });
  oldSteps.filter((s) => !kept.has(s.id)).forEach((s) => steps.push({ kind: 'removed', id: s.id, text: s.text }));
  return { fields, steps, changed: fields.length > 0 || steps.some((s) => s.kind !== 'same') };
}

const KIND_LABEL = { added: 'Added', removed: 'Removed', changed: 'Reworded', same: 'Unchanged' };
const KIND_COLOR = { added: 'success.main', removed: 'error.main', changed: 'warning.main', same: 'text.muted' };

function Diff({ diff }) {
  if (!diff.changed) return <Typography sx={{ fontSize: 14, color: 'text.muted' }}>The two versions read the same.</Typography>;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {diff.fields.map((f) => (
        <Box key={f.name}>
          <Typography component="h3" sx={{ fontSize: 14, fontWeight: 600, mb: 0.5 }}>
            {f.label}
          </Typography>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
            <Box aria-label={`${f.label}, current`} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: '10px', p: 1.25, minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, color: 'text.muted', mb: 0.5 }}>Current</Typography>
              {f.before ? <Markdown sx={{ fontSize: 14 }}>{f.before}</Markdown> : <Typography sx={{ fontSize: 14, color: 'text.muted' }}>Empty</Typography>}
            </Box>
            <Box aria-label={`${f.label}, proposed`} sx={{ border: '1px solid', borderColor: 'primary.main', borderRadius: '10px', p: 1.25, minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, color: 'text.muted', mb: 0.5 }}>New</Typography>
              {f.after ? <Markdown sx={{ fontSize: 14 }}>{f.after}</Markdown> : <Typography sx={{ fontSize: 14, color: 'text.muted' }}>Empty</Typography>}
            </Box>
          </Box>
        </Box>
      ))}
      <Box>
        <Typography component="h3" sx={{ fontSize: 14, fontWeight: 600, mb: 0.5 }}>
          Steps
        </Typography>
        <Box component="ol" aria-label="Step changes" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.75 }}>
          {diff.steps.map((s) => (
            <Box component="li" key={`${s.kind}-${s.id}`} sx={{ display: 'flex', gap: 1, alignItems: 'baseline', minWidth: 0 }}>
              <Box component="span" sx={{ flexShrink: 0, width: 76, fontSize: 12, fontWeight: 600, color: KIND_COLOR[s.kind] }}>
                {KIND_LABEL[s.kind]}
              </Box>
              <Box sx={{ minWidth: 0, fontSize: 14, overflowWrap: 'anywhere', textDecoration: s.kind === 'removed' ? 'line-through' : 'none' }}>
                {s.text}
                {s.was && (
                  <Box component="span" sx={{ display: 'block', fontSize: 12.5, color: 'text.muted' }}>
                    {`was: ${s.was}`}
                  </Box>
                )}
              </Box>
            </Box>
          ))}
        </Box>
      </Box>
    </Box>
  );
}

/**
 * A dialog that compares two versions of a plan, read by id: `beforeId` is the version that is current, `afterId`
 * the one it would be replaced by. Everything shown is plan text, through the safe Markdown component or as text.
 */
export function PlanCompareDialog({ open, onClose, beforeId, afterId }) {
  const before = usePlan(open ? beforeId : null);
  const after = usePlan(open ? afterId : null);
  const failed = before.isError || after.isError;
  const ready = before.data && after.data;
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md" aria-labelledby="plan-compare-title">
      <DialogTitle id="plan-compare-title">Compare versions</DialogTitle>
      <DialogContent dividers>
        {failed && <Alert severity="error">Could not load the versions to compare.</Alert>}
        {!failed && !ready && <Skeleton variant="rounded" height={120} aria-label="Loading the versions" role="status" />}
        {!failed && ready && <Diff diff={diffPlans(before.data, after.data)} />}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
