import React, { useEffect, useMemo, useState } from 'react';
import { Box, ButtonBase, CircularProgress } from '@mui/material';
import {
  Check as CheckIcon,
  ErrorOutline as ErrorIcon,
  ExpandMore as ExpandMoreIcon,
  StopCircleOutlined as StoppedIcon,
} from '@mui/icons-material';
import ChatMessage from './ChatMessage';
import Markdown from './Markdown';
import ToolMessage from './ToolMessage';
import { toStep } from './ToolGroup';
import { toolLabel } from './toolLabels';
import { formatElapsed, subAgentInfo } from './subAgentInfo';
import { stepDomId, subAgentDomId } from './domIds';
import { TOOL_ROLES } from './groupMessages';

/** DOM ids of everything inside an entry (and its own), so a rail click can open the card that holds it. */
function containedIds(entry) {
  const ids = new Set([subAgentDomId(entry.callId)]);
  const visit = (e) =>
    e.children.forEach((c) => {
      if (c.role === 'subagent') {
        ids.add(subAgentDomId(c.callId));
        ids.add(stepDomId(c.callId));
        visit(c);
      } else if (c.callId) ids.add(stepDomId(c.callId));
    });
  visit(entry);
  return ids;
}

/** Re-render once a second while `running`, so the elapsed time ticks. */
function useNow(running) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

const sectionLabelSx = { fontSize: 12, color: 'text.muted', mb: 0.5 };

function StatusIcon({ status }) {
  if (status === 'running') return <CircularProgress size={16} thickness={5} aria-label="Running" />;
  if (status === 'failed') return <ErrorIcon sx={{ fontSize: 18, color: 'error.main' }} titleAccess="Failed" />;
  if (status === 'stopped') return <StoppedIcon sx={{ fontSize: 18, color: 'text.muted' }} titleAccess="Stopped" />;
  return <CheckIcon sx={{ fontSize: 18, color: 'success.main' }} titleAccess="Done" />;
}

/**
 * One sub-agent (a `task` call) as a single card. Collapsed by default, also while it runs: the header
 * shows the agent, the brief on one line, the live step and the elapsed time. Expanded: the full brief,
 * the agent's steps and thoughts, and its final report.
 */
const SubAgentCard = React.memo(function SubAgentCard({ entry, active, revealRequest = null }) {
  const [open, setOpen] = useState(false);
  const bodyId = React.useId();
  const info = useMemo(() => subAgentInfo(entry, active), [entry, active]);
  const ids = useMemo(() => containedIds(entry), [entry]);
  const running = info.status === 'running';
  const now = useNow(running);

  useEffect(() => {
    if (revealRequest && ids.has(revealRequest.id)) setOpen(true);
  }, [revealRequest, ids]);

  const end = info.endedAt !== undefined ? info.endedAt : running ? now : undefined;
  const elapsed = info.startedAt !== undefined && end !== undefined ? formatElapsed(end - info.startedAt) : '';
  const steps = `${info.stepCount} ${info.stepCount === 1 ? 'step' : 'steps'}`;
  let status;
  if (running) status = info.runningToolName ? `Running ${toolLabel(info.runningToolName)}…` : 'Working…';
  else if (info.status === 'failed') status = `Failed, ${steps}`;
  else if (info.status === 'stopped') status = `Stopped, ${steps}`;
  else status = steps;

  const children = entry.children;

  return (
    <Box
      id={subAgentDomId(entry.callId)}
      tabIndex={-1}
      sx={{ border: '1px solid', borderColor: 'border.default', borderRadius: '14px', overflow: 'hidden', outline: 'none' }}
    >
      <ButtonBase
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        sx={{
          width: '100%',
          minHeight: 56,
          px: 1.75,
          py: 1,
          gap: 1.25,
          justifyContent: 'flex-start',
          alignItems: 'center',
          textAlign: 'left',
          color: 'text.primary',
          '&.Mui-focusVisible': { outlineOffset: '-2px' }, // the card clips overflow
        }}
      >
        <StatusIcon status={info.status} />
        <Box component="span" sx={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1, gap: 0.25 }}>
          <Box component="span" sx={{ display: 'flex', alignItems: 'baseline', gap: 1, minWidth: 0 }}>
            <Box component="span" sx={{ fontSize: 14, fontWeight: 600, flexShrink: 0 }}>
              {info.label}
            </Box>
            <Box
              component="span"
              title={status}
              sx={{ fontSize: 13, color: 'text.muted', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
            >
              {status}
              {elapsed ? ` · ${elapsed}` : ''}
            </Box>
          </Box>
          {info.description && (
            <Box
              component="span"
              title={info.description}
              sx={{ fontSize: 13, color: 'text.secondary', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
            >
              {info.description.replace(/\s+/g, ' ')}
            </Box>
          )}
        </Box>
        <ExpandMoreIcon
          sx={{ fontSize: 18, color: 'text.muted', flexShrink: 0, transition: 'transform 0.15s', transform: open ? 'rotate(180deg)' : 'none' }}
        />
      </ButtonBase>
      {open && (
        <Box
          id={bodyId}
          sx={{ borderTop: '1px solid', borderColor: 'border.default', px: 1.75, py: 1.25, display: 'flex', flexDirection: 'column', gap: 1.5 }}
        >
          {info.description && (
            <Box>
              <Box sx={sectionLabelSx}>Task</Box>
              <Box sx={{ fontSize: 13.5, lineHeight: 1.55, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 240, overflowY: 'auto' }}>
                {info.description}
              </Box>
            </Box>
          )}
          {children.length > 0 && (
            <Box>
              <Box sx={sectionLabelSx}>Steps</Box>
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
                {children.map((child, index) => {
                  if (child.role === 'subagent') {
                    return (
                      <SubAgentCard
                        key={`sub-${child.callId}`}
                        entry={child}
                        active={active && running}
                        revealRequest={revealRequest}
                      />
                    );
                  }
                  if (TOOL_ROLES.has(child.role)) {
                    return <ToolMessage key={child.callId || `step-${index}`} step={toStep(child, running)} />;
                  }
                  return <ChatMessage key={`m-${index}`} role={child.role} text={child.text} />;
                })}
              </Box>
            </Box>
          )}
          {info.report && (
            <Box>
              <Box sx={sectionLabelSx}>{info.status === 'failed' ? 'Error' : 'Report'}</Box>
              <Markdown>{info.report}</Markdown>
            </Box>
          )}
        </Box>
      )}
    </Box>
  );
});

export default SubAgentCard;
