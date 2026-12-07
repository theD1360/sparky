import React, { useMemo, useState } from 'react';
import { Box, ButtonBase, CircularProgress } from '@mui/material';
import {
  Check as CheckIcon,
  ErrorOutline as ErrorIcon,
  ExpandMore as ExpandMoreIcon,
} from '@mui/icons-material';
import { toolLabel, usedSkill } from './toolLabels';
import { stepDomId } from './domIds';

/** One line summary of the arguments: first string value, otherwise compact JSON. */
export function summarizeArgs(args) {
  if (args === null || args === undefined) return '';
  if (typeof args !== 'object') return String(args).replace(/\s+/g, ' ');
  const values = Object.values(args);
  if (values.length === 0) return '';
  const firstString = values.find((v) => typeof v === 'string' && v.trim());
  const raw = firstString !== undefined ? firstString : JSON.stringify(args);
  return String(raw).replace(/\s+/g, ' ').trim();
}

/** Extract the displayable result from the raw result string / toolData. */
export function extractResult(result, toolData) {
  try {
    const parsed = typeof result === 'string' ? JSON.parse(result) : result;
    if (typeof parsed === 'object' && parsed !== null) {
      return parsed.result !== undefined ? parsed.result : parsed;
    }
    return result;
  } catch {
    return toolData?.result?.result_content || toolData?.result_content || result;
  }
}

function formatResult(content) {
  if (content === null || content === undefined || content === '') return 'No result';
  if (typeof content === 'object') return JSON.stringify(content, null, 2);
  return String(content);
}

const codeSx = {
  m: 0,
  p: '10px 12px',
  bgcolor: 'surface.code',
  border: '1px solid',
  borderColor: 'border.default',
  borderRadius: '10px',
  fontFamily: 'var(--sp-font-mono)',
  fontSize: 12.5,
  lineHeight: 1.55,
  color: 'text.secondary',
  overflow: 'auto',
  whiteSpace: 'pre-wrap',
  overflowWrap: 'anywhere',
};

function StatusSlot({ state }) {
  if (state === 'running') return <CircularProgress size={14} thickness={5} aria-label="Running" />;
  if (state === 'error') return <ErrorIcon sx={{ fontSize: 16, color: 'error.main' }} titleAccess="Failed" />;
  if (state === 'none') return <Box component="span" sx={{ fontSize: 12, color: 'text.muted' }}>No result</Box>;
  return <CheckIcon sx={{ fontSize: 16, color: 'success.main' }} titleAccess="Done" />;
}

/**
 * A single tool step inside a ToolGroup: name, one-line argument summary and status.
 * Clicking the row reveals the full parameters and result.
 */
/** ToolGroup rebuilds step objects when it re-renders; compare their fields, not their identity. */
const sameStep = (a, b) => {
  const x = a.step;
  const y = b.step;
  return (
    x === y ||
    (x.name === y.name && x.args === y.args && x.result === y.result && x.toolData === y.toolData && x.state === y.state)
  );
};

const ToolMessage = React.memo(function ToolMessage({ step }) {
  const [open, setOpen] = useState(false);
  const { name, args, result, toolData, state, callId } = step;
  const detailId = React.useId();
  const skill = usedSkill(name, args);

  // Parsing and pretty-printing large JSON results is only needed once the step is expanded,
  // and only again when the step data changes.
  const hasResult = state !== 'running' && state !== 'none';
  const resultText = useMemo(
    () => (open && hasResult ? formatResult(extractResult(result, toolData)) : null),
    [open, hasResult, result, toolData]
  );
  const argsText = useMemo(() => (open ? JSON.stringify(args || {}, null, 2) : null), [open, args]);
  const messages = toolData?.result?.messages || toolData?.messages || null;
  const messagesText = useMemo(
    () =>
      open && messages && messages.length > 0
        ? messages.map((m) => (typeof m === 'string' ? m : JSON.stringify(m, null, 2))).join('\n\n')
        : null,
    [open, messages]
  );

  return (
    // The id lets the rail scroll to this step (focusable by script only).
    <Box id={callId ? stepDomId(callId) : undefined} tabIndex={callId ? -1 : undefined} sx={{ outline: 'none' }}>
      <ButtonBase
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={open ? detailId : undefined}
        sx={{
          width: '100%',
          justifyContent: 'space-between',
          gap: 1.5,
          minHeight: 36,
          px: 0.5,
          borderRadius: '8px',
          textAlign: 'left',
          fontSize: 13,
          '&:hover': { bgcolor: 'surface.hover' },
        }}
      >
        <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
          {skill ? (
            <Box
              component="span"
              sx={{
                flexShrink: 0,
                px: 1,
                py: '1px',
                border: '1px solid',
                borderColor: 'border.strong',
                borderRadius: '999px',
                fontSize: 12.5,
                color: 'text.primary',
              }}
            >
              {`Used skill: ${skill.name}`}
            </Box>
          ) : (
            <Box component="span" sx={{ fontFamily: 'var(--sp-font-mono)', color: 'text.muted', flexShrink: 0 }}>
              {toolLabel(name)}
            </Box>
          )}
          <Box
            component="span"
            sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: skill ? 'text.muted' : 'text.primary' }}
          >
            {skill ? (skill.pinned ? 'pinned by you' : skill.source) : summarizeArgs(args)}
          </Box>
        </Box>
        <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexShrink: 0 }}>
          <StatusSlot state={state} />
          <ExpandMoreIcon
            sx={{ fontSize: 16, color: 'text.muted', transition: 'transform 0.15s', transform: open ? 'rotate(180deg)' : 'none' }}
          />
        </Box>
      </ButtonBase>
      {open && (
        <Box id={detailId} sx={{ display: 'flex', flexDirection: 'column', gap: 1, py: 1, px: 0.5 }}>
          <Box sx={{ fontSize: 12, color: 'text.muted' }}>Parameters</Box>
          <Box component="pre" sx={{ ...codeSx, maxHeight: 320 }}>
            {argsText}
          </Box>
          {resultText !== null && (
            <>
              <Box sx={{ fontSize: 12, color: 'text.muted' }}>Result</Box>
              <Box component="pre" sx={{ ...codeSx, maxHeight: 320 }}>
                {resultText}
              </Box>
            </>
          )}
          {messagesText !== null && (
            <>
              <Box sx={{ fontSize: 12, color: 'text.muted' }}>Messages ({messages.length})</Box>
              <Box component="pre" sx={{ ...codeSx, maxHeight: 320 }}>
                {messagesText}
              </Box>
            </>
          )}
        </Box>
      )}
    </Box>
  );
}, sameStep);

export default ToolMessage;
