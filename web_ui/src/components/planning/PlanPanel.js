import React, { useState } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { Alert, Box, Button, Skeleton, Typography } from '@mui/material';
import Markdown from '../chat/Markdown';
import { announce } from '../chat/announce';
import { PlanSteps, PlanStatusChip, isRunnable } from './PlanParts';
import PlanEditor from './PlanEditor';
import PlanVersions from './PlanVersions';
import PlanRunLog from './PlanRunLog';
import { PlanCompareDialog } from './PlanCompare';
import { useAbandonPlan, useApprovePlan, usePlan } from '../../query/hooks/usePlans';
import { useDeleteDocument } from '../../query/hooks/useDocuments';
import { formatUploaded } from '../../utils/documents';

/** The new-task dialog, prefilled to run this plan: the command carries the plan's stable id, so it follows edits. */
export const scheduleState = (plan) => ({
  newTask: { name: `Run plan: ${plan.title || plan.name}`.slice(0, 120), prompt: `/execute-plan ${plan.plan_id || plan.id}` },
});

const SCHEDULABLE = ['approved', 'in_progress', 'done'];

/**
 * The Plan tab of the document viewer: status, goal, every step with its status and note, the run log (collapsible), the chats that worked on
 * the plan, and the buttons that change it (Approve a draft, Run in a new chat, Edit, Schedule, Abandon). Edit opens
 * the editor; saving makes a new version. A version that is not the latest opens read-only, and a change Sparky
 * proposed (or the proposal waiting on this plan) can be compared, approved or discarded. All text is model output
 * and goes through the safe Markdown component or is rendered as plain text.
 */
function PlanPanel({ docId }) {
  const { data: plan, isPending, isError, error, refetch } = usePlan(docId);
  const approve = useApprovePlan();
  const abandon = useAbandonPlan();
  const discard = useDeleteDocument();
  const navigate = useNavigate();
  const [problem, setProblem] = useState('');
  const [editing, setEditing] = useState(false);
  const [comparing, setComparing] = useState(null);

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
  const busy = approve.isPending || abandon.isPending || discard.isPending;
  const chats = Array.isArray(plan.chats) ? plan.chats : [];
  const isProposal = Boolean(plan.proposed_for);
  const isOld = !isProposal && plan.is_latest === false;
  const current = !isProposal && !isOld;
  const waiting = current && plan.proposal ? plan.proposal : null;
  const hasHistory = (plan.version_count || 1) > 1 || isProposal || Boolean(waiting);

  const discardProposal = (id, backTo) =>
    act(async () => {
      await discard.mutateAsync({ id });
      announce('Proposed change discarded');
      navigate(`/documents/${encodeURIComponent(backTo)}`);
    });

  if (editing && current) {
    return (
      <PlanEditor
        plan={plan}
        onCancel={() => setEditing(false)}
        onSaved={(saved) => {
          setEditing(false);
          announce('Plan saved as a new version');
          navigate(`/documents/${encodeURIComponent(saved.id)}`, { replace: true });
        }}
      />
    );
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <PlanStatusChip status={plan.status} />
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
          {`${finished} of ${counts.total || 0} steps done`}
          {plan.version ? ` · version ${plan.version}` : ''}
        </Typography>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', ml: 'auto' }}>
          {isProposal && (
            <>
              <Button size="small" variant="contained" disabled={busy} onClick={() => act(() => approve.mutateAsync({ id: plan.id }))}>
                Approve this change
              </Button>
              <Button size="small" variant="outlined" onClick={() => setComparing({ before: plan.proposed_for, after: plan.id })}>
                Compare
              </Button>
              <Button size="small" color="inherit" disabled={busy} onClick={() => discardProposal(plan.id, plan.proposed_for)}>
                Discard
              </Button>
            </>
          )}
          {current && plan.status === 'draft' && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => act(() => approve.mutateAsync({ id: plan.id }))}>
              Approve
            </Button>
          )}
          {current && isRunnable(plan) && (
            <Button size="small" variant="contained" disabled={busy} onClick={() => navigate('/chat', { state: { runPlan: plan.name } })}>
              Run in a new chat
            </Button>
          )}
          {current && SCHEDULABLE.includes(plan.status) && (
            <Button size="small" variant="outlined" disabled={busy} onClick={() => navigate('/tasks', { state: scheduleState(plan) })}>
              Schedule...
            </Button>
          )}
          {current && plan.status !== 'abandoned' && (
            <Button size="small" variant="outlined" disabled={busy} onClick={() => setEditing(true)}>
              Edit
            </Button>
          )}
          {current && plan.status !== 'done' && plan.status !== 'abandoned' && (
            <Button size="small" color="inherit" disabled={busy} onClick={() => act(() => abandon.mutateAsync({ id: plan.id }))}>
              Abandon
            </Button>
          )}
        </Box>
      </Box>
      {current && plan.status === 'draft' && (
        <Alert severity="info">
          This plan is a draft. Sparky does not search or cite it, and cannot run it, until you approve it.
        </Alert>
      )}
      {isOld && (
        <Alert severity="info" action={<Button color="inherit" size="small" component={RouterLink} to={`/documents/${encodeURIComponent(plan.latest_id)}`}>Open the latest</Button>}>
          {`This is version ${plan.version} of ${plan.version_count}, shown as it was. It is read-only.`}
        </Alert>
      )}
      {isProposal && (
        <Alert severity="info">
          Sparky proposed this change to{' '}
          <RouterLink to={`/documents/${encodeURIComponent(plan.proposed_for)}`}>the plan</RouterLink>
          {plan.note ? `: ${plan.note}` : '.'} The plan stays as it is, and keeps running, until you approve it.
        </Alert>
      )}
      {waiting && (
        <Alert
          severity="info"
          action={
            <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
              <Button color="inherit" size="small" component={RouterLink} to={`/documents/${encodeURIComponent(waiting.id)}`}>
                Review
              </Button>
              <Button color="inherit" size="small" onClick={() => setComparing({ before: plan.id, after: waiting.id })}>
                Compare
              </Button>
              <Button color="inherit" size="small" disabled={busy} onClick={() => discardProposal(waiting.id, plan.id)}>
                Discard
              </Button>
            </Box>
          }
        >
          {`Sparky proposed a change to this plan${waiting.note ? `: ${waiting.note}` : '.'}`}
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
      <PlanRunLog log={plan.log} />
      {chats.length > 0 && (
        <Box>
          <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600, mb: 0.75 }}>
            Chats
          </Typography>
          <Box component="ul" aria-label="Chats that worked on this plan" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            {chats.map((c) => (
              <Box component="li" key={`${c.chat_id}-${c.started_at}`} sx={{ fontSize: 13.5 }}>
                <RouterLink to={`/chat/${encodeURIComponent(c.chat_id)}`}>{`${c.unattended ? 'Scheduled run' : 'Chat'} started ${formatUploaded(c.started_at)}`}</RouterLink>
                {c.chat_id === plan.active_chat_id ? ' · running now' : c.note && !c.unattended ? ` · ${c.note}` : ''}
              </Box>
            ))}
          </Box>
        </Box>
      )}
      {hasHistory && (
        <Box>
          <Typography component="h2" sx={{ fontSize: 14, fontWeight: 600, mb: 0.75 }}>
            Versions
          </Typography>
          <PlanVersions planId={plan.id} currentId={plan.id} />
        </Box>
      )}
      <PlanCompareDialog
        open={Boolean(comparing)}
        onClose={() => setComparing(null)}
        beforeId={comparing && comparing.before}
        afterId={comparing && comparing.after}
      />
    </Box>
  );
}

export default PlanPanel;
