import React, { useState } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { Alert, Box, Button, Skeleton, Typography } from '@mui/material';
import Markdown from '../chat/Markdown';
import { PlanSteps, PlanStatusChip, isRunnable } from './PlanParts';
import { useAbandonPlan, useApprovePlan, usePlan } from '../../query/hooks/usePlans';
import { formatUploaded } from '../../utils/documents';

/**
 * The Plan tab of the document viewer: status, goal, every step with its status and note, the chats that worked on
 * the plan, and the buttons that change it (Approve a draft, Run in a new chat, Abandon). All text is model output
 * and goes through the safe Markdown component or is rendered as plain text.
 */
function PlanPanel({ docId }) {
  const { data: plan, isPending, isError, error, refetch } = usePlan(docId);
  const approve = useApprovePlan();
  const abandon = useAbandonPlan();
  const navigate = useNavigate();
  const [problem, setProblem] = useState('');

  const act = async (fn) => {
    setProblem('');
    try {
      await fn();
    } catch (e) {
      setProblem((e && (e.detail || e.message)) || 'That did not work. Try again.');
    }
  };

  if (isPending) return <Skeleton variant="rounded" height={160} aria-label="Loading the plan" role="status" />;
  if (isError) {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
        {(error && (error.detail || error.message)) || 'Failed to load the plan'}
      </Alert>
    );
  }

  const counts = plan.step_counts || {};
  const finished = (counts.completed || 0) + (counts.skipped || 0);
  const busy = approve.isPending || abandon.isPending;
  const chats = Array.isArray(plan.chats) ? plan.chats : [];

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <PlanStatusChip status={plan.status} />
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
          {`${finished} of ${counts.total || 0} steps done`}
        </Typography>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', ml: 'auto' }}>
          {plan.status === 'draft' && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => act(() => approve.mutateAsync({ id: plan.id }))}>
              Approve
            </Button>
          )}
          {isRunnable(plan) && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => navigate('/chat', { state: { runPlan: plan.name } })}>
              Run in a new chat
            </Button>
          )}
          {plan.status !== 'done' && plan.status !== 'abandoned' && (
            <Button size="small" color="inherit" disabled={busy} onClick={() => act(() => abandon.mutateAsync({ id: plan.id }))}>
              Abandon
            </Button>
          )}
        </Box>
      </Box>
      {plan.status === 'draft' && (
        <Alert severity="info">
          This plan is a draft. Sparky does not search or cite it, and cannot run it, until you approve it.
        </Alert>
      )}
      {problem && (
        <Alert severity="error" onClose={() => setProblem('')}>
          {problem}
        </Alert>
      )}
      {plan.goal && (
        <Box>
          <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600, mb: 0.5 }}>
            Goal
          </Typography>
          <Markdown sx={{ fontSize: 14 }}>{plan.goal}</Markdown>
        </Box>
      )}
      <Box>
        <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600, mb: 0.75 }}>
          Steps
        </Typography>
        <PlanSteps steps={plan.steps} showNotes label="Steps" />
      </Box>
      {chats.length > 0 && (
        <Box>
          <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600, mb: 0.75 }}>
            Chats
          </Typography>
          <Box component="ul" aria-label="Chats that worked on this plan" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            {chats.map((c) => (
              <Box component="li" key={`${c.chat_id}-${c.started_at}`} sx={{ fontSize: 13.5 }}>
                <RouterLink to={`/chat/${encodeURIComponent(c.chat_id)}`}>{`Chat started ${formatUploaded(c.started_at)}`}</RouterLink>
                {c.chat_id === plan.active_chat_id ? ' · running now' : c.note ? ` · ${c.note}` : ''}
              </Box>
            ))}
          </Box>
        </Box>
      )}
    </Box>
  );
}

export default PlanPanel;
