import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Box, ButtonBase, CircularProgress, IconButton } from '@mui/material';
import { planStatusLabel } from '../planning/PlanParts';
import {
  AttachFile as AttachmentIcon,
  Check as CheckIcon,
  Close as CloseIcon,
  ErrorOutline as ErrorIcon,
  RadioButtonUnchecked as PendingIcon,
  StopCircleOutlined as StoppedIcon,
  WarningAmberOutlined as WarningIcon,
} from '@mui/icons-material';

const ellipsisSx = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 };

/** A rail row: a button when it can scroll to something in the chat, plain text otherwise. */
function Row({ targetId, onReveal, title, children }) {
  const sx = {
    display: 'flex',
    alignItems: 'center',
    gap: 1,
    width: '100%',
    minHeight: 32,
    px: 0.75,
    borderRadius: '8px',
    fontSize: 13,
    textAlign: 'left',
    color: 'text.primary',
    justifyContent: 'flex-start',
  };
  if (!targetId) {
    return (
      <Box title={title} sx={sx}>
        {children}
      </Box>
    );
  }
  return (
    <ButtonBase title={title} onClick={() => onReveal && onReveal(targetId)} sx={{ ...sx, '&:hover': { bgcolor: 'surface.hover' } }}>
      {children}
    </ButtonBase>
  );
}

function Section({ title, empty, isEmpty, children }) {
  const id = React.useId();
  return (
    <Box component="section" aria-labelledby={id} sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Box id={id} component="h3" sx={{ m: 0, px: 0.75, fontSize: 12, fontWeight: 600, color: 'text.muted', letterSpacing: 0.2 }}>
        {title}
      </Box>
      {isEmpty ? (
        <Box sx={{ px: 0.75, fontSize: 13, color: 'text.muted' }}>{empty}</Box>
      ) : (
        <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.25 }}>
          {children}
        </Box>
      )}
    </Box>
  );
}

const TODO_ICON = {
  completed: <CheckIcon sx={{ fontSize: 16, color: 'success.main' }} titleAccess="Completed" />,
  in_progress: <CircularProgress size={14} thickness={5} aria-label="In progress" />,
  pending: <PendingIcon sx={{ fontSize: 16, color: 'text.muted' }} titleAccess="Pending" />,
};

const AGENT_ICON = {
  running: <CircularProgress size={14} thickness={5} aria-label="Running" />,
  done: <CheckIcon sx={{ fontSize: 16, color: 'success.main' }} titleAccess="Done" />,
  failed: <ErrorIcon sx={{ fontSize: 16, color: 'error.main' }} titleAccess="Failed" />,
  stopped: <StoppedIcon sx={{ fontSize: 16, color: 'text.muted' }} titleAccess="Stopped" />,
};

const FILE_MARKER = { read: 'Read', written: 'Written', deleted: 'Deleted' };

const normalise = (text) => String(text || '').replace(/\s+/g, ' ').trim().toLowerCase();

/**
 * The Progress list. While the chat runs (or just finished) a plan, its steps and their saved statuses come
 * first (`note_plan_step` and `write_todos` both save to the plan), then todos of the latest `write_todos`
 * that are not plan steps. Only the latest in-progress step shows as current. Without a plan it is the
 * latest todo list, or null.
 */
export function progressList(plan, todos) {
  const steps = plan && Array.isArray(plan.steps) ? plan.steps : [];
  if (!steps.length) return todos || null;
  const lastCurrent = steps.map((s) => s.status).lastIndexOf('in_progress');
  const items = steps.map((s, index) => ({
    content: s.text,
    status: s.status === 'skipped' ? 'completed' : s.status === 'in_progress' && index !== lastCurrent ? 'pending' : s.status,
  }));
  const known = new Set(steps.flatMap((s) => [normalise(s.text), ...(s.aliases || []).map(normalise)]));
  const ids = new Set(steps.map((s) => s.id));
  (todos || []).forEach((t) => {
    const prefixed = /^\s*\[(s\d+)\]/i.exec(t.content);
    if (known.has(normalise(t.content)) || (prefixed && ids.has(prefixed[1].toLowerCase()))) return;
    items.push(t);
  });
  return items;
}

/**
 * Side panel of the chat: progress, sub-agents, files, findings and approvals, all derived from the
 * transcript (see deriveRail). `onReveal(domId)` asks the chat to scroll to that entry. Everything is
 * rendered as text.
 */
function ChatRail({ rail, onReveal, onClose }) {
  const { progress, subagents, files, attachments, findings, approvals, plan } = rail;
  const progressItems = progressList(plan, progress);
  return (
    <Box
      component="aside"
      aria-label="Chat details"
      sx={{ height: '100%', overflowY: 'auto', boxSizing: 'border-box', px: 1.5, py: 1.5, display: 'flex', flexDirection: 'column', gap: 2.5 }}
    >
      {onClose && (
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', px: 0.75 }}>
          <Box component="h2" sx={{ m: 0, fontSize: 15, fontWeight: 600 }}>
            Details
          </Box>
          <IconButton aria-label="Close details" onClick={onClose} size="small">
            <CloseIcon fontSize="small" />
          </IconButton>
        </Box>
      )}

      <Section title="Progress" empty="No plan yet" isEmpty={!progressItems}>
        {plan && (
          <li>
            <Row title={`Plan: ${plan.title}`}>
              <Box component={RouterLink} to={`/documents/${encodeURIComponent(plan.id)}`} sx={{ ...ellipsisSx, fontWeight: 500, color: 'text.primary' }}>
                {plan.title}
              </Box>
              <Box component="span" sx={{ fontSize: 12, color: 'text.muted', flexShrink: 0, ml: 'auto' }}>
                {planStatusLabel(plan.status)}
              </Box>
            </Row>
          </li>
        )}
        {(progressItems || []).map((todo, index) => (
          <li key={index}>
            <Row title={todo.content}>
              {TODO_ICON[todo.status]}
              <Box component="span" sx={{ ...ellipsisSx, textDecoration: todo.status === 'completed' ? 'line-through' : 'none', color: todo.status === 'completed' ? 'text.muted' : 'text.primary' }}>
                {todo.content}
              </Box>
            </Row>
          </li>
        ))}
      </Section>

      <Section title="Sub-agents" empty="None yet" isEmpty={subagents.length === 0}>
        {subagents.map((agent) => (
          <li key={agent.callId}>
            <Row targetId={agent.targetId} onReveal={onReveal} title={agent.description ? `${agent.name}: ${agent.description}` : agent.name}>
              {AGENT_ICON[agent.status]}
              <Box component="span" sx={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1 }}>
                <Box component="span" sx={{ ...ellipsisSx, fontWeight: 500 }}>
                  {agent.name}
                </Box>
                {agent.description && (
                  <Box component="span" sx={{ ...ellipsisSx, fontSize: 12, color: 'text.muted' }}>
                    {agent.description.replace(/\s+/g, ' ')}
                  </Box>
                )}
              </Box>
              <Box component="span" sx={{ fontSize: 12, color: 'text.muted', flexShrink: 0 }}>
                {agent.steps} {agent.steps === 1 ? 'step' : 'steps'}
              </Box>
            </Row>
          </li>
        ))}
      </Section>

      <Section title="Files" empty="No files yet" isEmpty={files.length === 0 && attachments.length === 0}>
        {files.map((file) => (
          <li key={`f-${file.path}`}>
            <Row targetId={file.targetId} onReveal={onReveal} title={file.path}>
              <Box component="span" sx={{ ...ellipsisSx, flex: 1, fontFamily: 'var(--sp-font-mono)', fontSize: 12.5 }}>
                {file.path}
              </Box>
              <Box component="span" sx={{ fontSize: 12, color: 'text.muted', flexShrink: 0 }}>
                {FILE_MARKER[file.kind]}
              </Box>
            </Row>
          </li>
        ))}
        {attachments.map((file) => (
          <li key={`a-${file.fileId || file.name}`}>
            <Row title={file.name}>
              <AttachmentIcon sx={{ fontSize: 16, color: 'text.muted', flexShrink: 0 }} />
              <Box component="span" sx={{ ...ellipsisSx, flex: 1 }}>
                {file.name}
              </Box>
              <Box component="span" sx={{ fontSize: 12, color: 'text.muted', flexShrink: 0 }}>
                Attached
              </Box>
            </Row>
          </li>
        ))}
      </Section>

      <Section title="Findings and approvals" empty="Nothing needs you" isEmpty={findings.length === 0 && approvals.length === 0}>
        {approvals.map((approval) => (
          <li key={approval.approvalId}>
            <Row targetId={approval.targetId} onReveal={onReveal} title={`Waiting for your approval: ${approval.label}`}>
              <WarningIcon sx={{ fontSize: 16, color: 'warning.main', flexShrink: 0 }} titleAccess="Waiting for your approval" />
              <Box component="span" sx={{ ...ellipsisSx, flex: 1 }}>
                {approval.label}
              </Box>
            </Row>
          </li>
        ))}
        {findings.map((finding, index) => (
          <li key={`${finding.targetId || 'finding'}-${index}`}>
            <Row targetId={finding.targetId} onReveal={onReveal} title={finding.title}>
              <Box component="span" sx={{ ...ellipsisSx, flex: 1 }}>
                {finding.title}
              </Box>
            </Row>
          </li>
        ))}
      </Section>
    </Box>
  );
}

export default ChatRail;
