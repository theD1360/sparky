import React, { useEffect, useRef, useState } from 'react';
import { Box, Button } from '@mui/material';
import {
  Check as CheckIcon,
  Close as CloseIcon,
  TerminalOutlined as TerminalIcon,
  TimerOutlined as ExpiredIcon,
  WarningAmberOutlined as WarningIcon,
} from '@mui/icons-material';
import { announce } from './announce';
import { commandOf, decisionsFor, extraArgsOf, isCommand, kindOf, revealHidden, targetOf } from './approval';

const RESULT = {
  approved: { label: 'Approved', icon: <CheckIcon sx={{ fontSize: 18, color: 'success.main' }} /> },
  denied: { label: 'Denied', icon: <CloseIcon sx={{ fontSize: 18, color: 'error.main' }} /> },
  expired: { label: 'Expired', icon: <ExpiredIcon sx={{ fontSize: 18, color: 'text.muted' }} /> },
  superseded: { label: 'Cancelled by your next message', icon: <CloseIcon sx={{ fontSize: 18, color: 'text.muted' }} /> },
};

const KIND = {
  shell: { one: 'a command', many: 'commands', label: 'Shell command' },
  file: { one: 'a file change', many: 'file changes', label: 'File change' },
  document: { one: 'a document deletion', many: 'document deletions', label: 'Delete document' },
  team_note: { one: 'a change to the team notes', many: 'changes to the team notes', label: 'Team note' },
  git: { one: 'a git action', many: 'git actions', label: 'Git action' },
  other: { one: 'an action', many: 'actions', label: 'Action' },
};

// Facts the card derives itself from the real tool name and arguments. The description beneath is
// written by the agent and may echo file content, so it is labelled as unverified and never styled
// like this header.
function TrustedHeader({ action }) {
  const kind = kindOf(action);
  const name = revealHidden(action.name || '');
  const target = revealHidden(targetOf(action));
  const rowSx = { display: 'flex', gap: 1, alignItems: 'baseline', flexWrap: 'wrap' };
  const labelSx = { fontSize: 12, fontWeight: 600, color: 'text.muted', minWidth: 52 };
  const valueSx = { fontFamily: 'var(--sp-font-mono)', fontSize: 13, color: 'text.primary', overflowWrap: 'anywhere' };
  return (
    <Box
      data-testid="approval-header"
      sx={{
        display: 'flex',
        flexDirection: 'column',
        gap: 0.5,
        px: 1.5,
        py: 1,
        bgcolor: 'surface.selected',
        border: '1px solid',
        borderColor: 'border.strong',
        borderLeftWidth: '4px',
        borderRadius: '10px',
      }}
    >
      <Box sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary' }}>{KIND[kind].label}</Box>
      <Box sx={rowSx}>
        <Box sx={labelSx}>Tool</Box>
        <Box data-testid="approval-tool" sx={valueSx}>{name.text}</Box>
      </Box>
      {target.text && (
        <Box sx={rowSx}>
          <Box sx={labelSx}>Target</Box>
          <Box data-testid="approval-target" sx={valueSx}>{target.text}</Box>
        </Box>
      )}
    </Box>
  );
}

function CommandBlock({ action }) {
  // Control and format characters (bidi overrides, zero-width, \r...) are shown as escapes: what the
  // user approves is what runs, with nothing hidden in the text.
  const command = revealHidden(commandOf(action));
  const extra = revealHidden(extraArgsOf(action));
  const hidden = command.hidden || extra.hidden;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
      {!isCommand(action) && <TrustedHeader action={action} />}
      {!isCommand(action) && (
        <Box sx={{ fontSize: 12, color: 'text.muted' }}>Description written by the agent, not checked:</Box>
      )}
      <Box
        component="pre"
        data-testid="approval-command"
        sx={{
          m: 0,
          p: 1.5,
          bgcolor: 'surface.code',
          border: '1px solid',
          borderColor: 'border.default',
          borderRadius: '10px',
          color: 'text.primary',
          fontFamily: 'var(--sp-font-mono)',
          fontSize: 13,
          lineHeight: 1.5,
          // Always the whole command: wrap, never clip or truncate.
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
          wordBreak: 'break-word',
          // A git change or file edit can be long: the block scrolls (a command never does).
          ...(isCommand(action) ? {} : { maxHeight: 360, overflowY: 'auto' }),
        }}
      >
        {command.text}
      </Box>
      {extra.text && (
        <Box
          component="pre"
          data-testid="approval-args"
          sx={{
            m: 0,
            px: 1.5,
            color: 'text.secondary',
            fontFamily: 'var(--sp-font-mono)',
            fontSize: 12,
            whiteSpace: 'pre-wrap',
            overflowWrap: 'anywhere',
          }}
        >
          {extra.text}
        </Box>
      )}
      {hidden && (
        <Box data-testid="approval-hidden-warning" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, fontSize: 13, color: 'warning.main' }}>
          <WarningIcon aria-hidden sx={{ fontSize: 16 }} />
          Contains hidden characters
        </Box>
      )}
    </Box>
  );
}

/**
 * The agent asks to run a shell command, change git, or edit a sensitive file. Shows the FULL command
 * (or the server's description of the change, scrollable when long), Approve / Deny while the
 * request is open, and a read-only result afterwards. Multiple actions are one list decided together.
 * Focus moves to the card when it appears and a screen reader is told.
 */
const ApprovalCard = React.memo(function ApprovalCard({ runId, approvalId, actions, expiresAt, state, onDecide }) {
  const cardRef = useRef(null);
  const [sent, setSent] = useState(false);
  const [lapsed, setLapsed] = useState(() => !!expiresAt && Date.parse(expiresAt) <= Date.now());
  const many = actions.length > 1;
  const kinds = new Set(actions.map(kindOf));
  const kindNames = kinds.size === 1 ? KIND[[...kinds][0]] : null;
  const title = kindNames
    ? kinds.has('shell')
      ? many
        ? `Sparky wants to run ${actions.length} commands`
        : 'Sparky wants to run a command'
      : kinds.has('document')
        ? many
          ? `Sparky wants to delete ${actions.length} documents`
          : 'Sparky wants to delete a document'
        : many
          ? `Sparky needs approval for ${actions.length} ${kindNames.many}`
          : `Sparky needs approval for ${kindNames.one}`
    : `Sparky needs approval for ${actions.length} actions`;
  const effective = state === 'pending' && lapsed ? 'expired' : state;
  const open = effective === 'pending';

  useEffect(() => {
    if (!open) return;
    announce(`${title}. Approve or deny.`);
    if (cardRef.current) cardRef.current.focus();
  }, [open, title]);

  // The server rejects an overdue request itself; the card just stops offering it.
  useEffect(() => {
    if (!open || !expiresAt) return undefined;
    const wait = Date.parse(expiresAt) - Date.now();
    if (Number.isNaN(wait)) return undefined;
    const timer = setTimeout(() => setLapsed(true), Math.max(0, wait));
    return () => clearTimeout(timer);
  }, [open, expiresAt]);

  // Re-offer the buttons when no answer came back (a refused or lost decision).
  useEffect(() => {
    if (!sent || !open) return undefined;
    const timer = setTimeout(() => setSent(false), 10000);
    return () => clearTimeout(timer);
  }, [sent, open]);

  const decide = (type) => {
    setSent(true);
    onDecide(runId, approvalId, decisionsFor(actions, type));
  };

  const result = RESULT[effective];

  return (
    <Box
      ref={cardRef}
      role="group"
      tabIndex={-1}
      aria-label={title}
      sx={{
        border: '1px solid',
        borderColor: open ? 'border.strong' : 'border.default',
        borderRadius: '14px',
        bgcolor: 'surface.raised',
        p: 2,
        display: 'flex',
        flexDirection: 'column',
        gap: 1.5,
        '&:focus-visible': { outline: '2px solid', outlineColor: 'text.primary', outlineOffset: '2px' },
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, fontSize: 15, fontWeight: 600, color: 'text.primary' }}>
        <TerminalIcon aria-hidden sx={{ fontSize: 20, color: 'text.muted' }} />
        {title}
      </Box>
      {many ? (
        <Box component="ol" sx={{ m: 0, pl: 3, display: 'flex', flexDirection: 'column', gap: 1 }}>
          {actions.map((action, index) => (
            <li key={index}>
              <CommandBlock action={action} />
            </li>
          ))}
        </Box>
      ) : (
        <CommandBlock action={actions[0]} />
      )}
      {open ? (
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          <Button variant="contained" color="primary" disabled={sent} onClick={() => decide('approve')}>
            Approve
          </Button>
          <Button variant="outlined" disabled={sent} onClick={() => decide('reject')}>
            Deny
          </Button>
        </Box>
      ) : (
        <Box role="status" sx={{ display: 'flex', alignItems: 'center', gap: 1, fontSize: 14, color: 'text.secondary' }}>
          {result.icon}
          {result.label}
        </Box>
      )}
    </Box>
  );
});

export default ApprovalCard;
