import React, { useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Alert, Box, Button, Skeleton } from '@mui/material';
import Markdown from './Markdown';
import { PlanSteps, PlanStatusChip, isRunnable } from '../planning/PlanParts';
import { PlanCompareDialog } from '../planning/PlanCompare';
import { usePlanRun } from './PlanRunContext';
import { useAbandonPlan, useApprovePlan, usePlan } from '../../query/hooks/usePlans';
import { useDeleteDocument } from '../../query/hooks/useDocuments';

const asSteps = (list) =>
  (Array.isArray(list) ? list : [])
    .filter((s) => typeof s === 'string' && s.trim())
    .map((text, i) => ({ id: `a${i}`, text, status: 'pending' }));

/**
 * The card a `save_plan` result shows in the chat: title, goal, steps with their status, and what the user can do
 * (Approve a draft, Run an approved plan here, Open it in the viewer, Discard a draft). Plan text is model output,
 * so the goal goes through the safe Markdown component and the steps are plain text. `args` are the tool call's
 * arguments, shown until the plan has loaded.
 */
function PlanCard({ planId, args = {} }) {
  const { data: plan, isPending, isError, error } = usePlan(planId);
  const approve = useApprovePlan();
  const abandon = useAbandonPlan();
  const discard = useDeleteDocument();
  const { runPlan } = usePlanRun();
  const [discarded, setDiscarded] = useState(false);
  const [problem, setProblem] = useState('');
  const [comparing, setComparing] = useState(false);

  const act = async (fn) => {
    setProblem('');
    try {
      await fn();
    } catch (e) {
      setProblem((e && (e.detail || e.message)) || 'That did not work. Try again.');
    }
  };

  if (discarded || (isError && error && error.status === 404)) {
    return (
      <Box sx={{ border: '1px solid', borderColor: 'border.default', borderRadius: '14px', px: 1.75, py: 1.25, fontSize: 14, color: 'text.muted' }}>
        {discarded ? 'Plan discarded.' : 'This plan was discarded, or is not available.'}
      </Box>
    );
  }

  const title = (plan && plan.title) || args.title || 'Plan';
  const goal = (plan && plan.goal) || args.goal || '';
  const steps = plan ? plan.steps : asSteps(args.steps);
  const status = plan ? plan.status : 'draft';
  // a change Sparky proposed to a plan (update_plan_text): a draft version, the approved plan stays until it is approved
  const proposal = Boolean(plan && plan.proposed_for);
  const busy = approve.isPending || abandon.isPending || discard.isPending;

  return (
    <Box
      role="group"
      aria-label={`${proposal ? 'Proposed change to plan' : 'Plan'}: ${title}`}
      sx={{ border: '1px solid', borderColor: 'border.default', borderRadius: '14px', px: 1.75, py: 1.5, display: 'flex', flexDirection: 'column', gap: 1.25 }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Box component="h3" sx={{ m: 0, fontSize: 15, fontWeight: 600, flex: '1 1 160px', minWidth: 0, overflowWrap: 'anywhere' }}>
          {title}
        </Box>
        {proposal && <Box component="span" sx={{ fontSize: 12, color: 'text.muted' }}>Proposed change</Box>}
        {plan ? <PlanStatusChip status={status} /> : <Skeleton variant="rounded" width={64} height={24} aria-label="Loading the plan" role="status" />}
      </Box>
      {proposal && (
        <Box sx={{ fontSize: 13.5, color: 'text.muted' }}>
          {`The approved plan stays as it is, and keeps running, until you approve this change.${plan.note ? ` ${plan.note}` : ''}`}
        </Box>
      )}
      {goal && <Markdown sx={{ fontSize: 14 }}>{goal}</Markdown>}
      <PlanSteps steps={steps} label={`Steps of ${title}`} />
      {isError && !isPending && <Alert severity="warning">Could not load the plan&apos;s current state.</Alert>}
      {problem && (
        <Alert severity="error" onClose={() => setProblem('')}>
          {problem}
        </Alert>
      )}
      {plan && (
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {status === 'draft' && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => act(() => approve.mutateAsync({ id: plan.id }))}>
              {proposal ? 'Approve change' : 'Approve'}
            </Button>
          )}
          {proposal && (
            <Button size="small" variant="outlined" onClick={() => setComparing(true)}>
              Compare
            </Button>
          )}
          {isRunnable(plan) && runPlan && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => runPlan(plan.name)}>
              {status === 'in_progress' ? 'Continue here' : 'Run'}
            </Button>
          )}
          <Button size="small" variant="outlined" component={RouterLink} to={`/documents/${encodeURIComponent(plan.id)}`}>
            Open
          </Button>
          {status === 'draft' && (
            <Button
              size="small"
              color="inherit"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  await discard.mutateAsync({ id: plan.id });
                  setDiscarded(true);
                })
              }
            >
              Discard
            </Button>
          )}
          {!proposal && (status === 'approved' || status === 'in_progress') && (
            <Button size="small" color="inherit" disabled={busy} onClick={() => act(() => abandon.mutateAsync({ id: plan.id }))}>
              Abandon
            </Button>
          )}
        </Box>
      )}
      {proposal && (
        <PlanCompareDialog open={comparing} onClose={() => setComparing(false)} beforeId={plan.proposed_for} afterId={plan.id} />
      )}
    </Box>
  );
}

export default PlanCard;
