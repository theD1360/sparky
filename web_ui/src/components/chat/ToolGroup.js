import React, { useEffect, useMemo, useState } from 'react';
import { Box, ButtonBase, CircularProgress } from '@mui/material';
import {
  Check as CheckIcon,
  ErrorOutline as ErrorIcon,
  ExpandMore as ExpandMoreIcon,
} from '@mui/icons-material';
import ToolMessage from './ToolMessage';
import { toolLabel } from './toolLabels';
import { stepDomId } from './domIds';

/** Normalise a transcript entry (tool_use / tool / tool_result) into a step. */
export function toStep(message, active) {
  if (message.role === 'tool') {
    const status = message.toolData?.result?.status || message.status;
    return {
      callId: message.callId,
      name: message.toolName || 'tool',
      args: message.args,
      result: message.result,
      toolData: message.toolData,
      state: status === 'error' ? 'error' : 'done',
    };
  }
  if (message.role === 'tool_use') {
    return {
      callId: message.callId,
      name: message.toolData?.name || message.toolName || 'tool',
      args: message.toolData?.args || message.args,
      toolData: message.toolData,
      // An unpaired tool_use is only "running" while the turn is still in progress.
      state: active ? 'running' : 'none',
    };
  }
  // Orphan tool_result
  const status = message.toolData?.status || message.status;
  return {
    callId: message.callId,
    name: message.toolData?.name || message.toolName || 'tool',
    args: undefined,
    result: message.text,
    toolData: message.toolData,
    state: status === 'error' ? 'error' : 'done',
  };
}

/**
 * Consecutive tool messages rendered as one bordered card.
 * Expanded while a step is running, collapsed once complete (unless the user toggled it).
 */
const ToolGroup = React.memo(function ToolGroup({ messages, active, revealRequest = null }) {
  const [userOpen, setUserOpen] = useState(null);
  const steps = useMemo(() => messages.map((m) => toStep(m, active)), [messages, active]);
  const bodyId = React.useId();

  // A click in the rail on one of this group's steps opens the group so the step can be scrolled to.
  const stepIds = useMemo(() => new Set(messages.filter((m) => m.callId).map((m) => stepDomId(m.callId))), [messages]);
  useEffect(() => {
    if (revealRequest && stepIds.has(revealRequest.id)) setUserOpen(true);
  }, [revealRequest, stepIds]);

  const running = steps.filter((s) => s.state === 'running');
  const failed = steps.filter((s) => s.state === 'error').length;
  const isRunning = running.length > 0;
  const open = userOpen === null ? isRunning : userOpen;

  let summary;
  if (isRunning) summary = `Running ${toolLabel(running[running.length - 1].name)}…`;
  else if (failed > 0) summary = `${steps.length} ${steps.length === 1 ? 'step' : 'steps'}, ${failed} failed`;
  else summary = `Used ${steps.length} ${steps.length === 1 ? 'tool' : 'tools'}`;

  const icon = isRunning ? (
    <CircularProgress size={16} thickness={5} aria-label="Running" />
  ) : failed > 0 ? (
    <ErrorIcon sx={{ fontSize: 18, color: 'error.main' }} />
  ) : (
    <CheckIcon sx={{ fontSize: 18, color: 'success.main' }} />
  );

  return (
    <Box sx={{ border: '1px solid', borderColor: 'border.default', borderRadius: '14px', overflow: 'hidden' }}>
      <ButtonBase
        onClick={() => setUserOpen(!open)}
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        sx={{
          width: '100%',
          minHeight: 46,
          '&.Mui-focusVisible': { outlineOffset: '-2px' }, // the card clips overflow
          px: 1.75,
          justifyContent: 'space-between',
          fontSize: 14,
          color: 'text.primary',
          textAlign: 'left',
        }}
      >
        <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
          {icon}
          <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {summary}
          </Box>
        </Box>
        <ExpandMoreIcon
          sx={{ fontSize: 18, color: 'text.muted', transition: 'transform 0.15s', transform: open ? 'rotate(180deg)' : 'none' }}
        />
      </ButtonBase>
      {open && (
        <Box id={bodyId} sx={{ borderTop: '1px solid', borderColor: 'border.default', px: 1.5, py: 0.75 }}>
          {steps.map((step, index) => (
            <ToolMessage key={index} step={step} />
          ))}
        </Box>
      )}
    </Box>
  );
});

export default ToolGroup;
