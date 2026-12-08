// Approval requests (the agent wants to run a shell command and waits for the user).
// Pure helpers for the `approval_request` / `approval_resolved` frames and the outgoing decision.

/** Transcript entry for an `approval_request` frame of the open chat (null for anything else). */
export function approvalEntryFromFrame(frame, activeChatId) {
  const data = frame && frame.data;
  if (!frame || !activeChatId || frame.chat_id !== activeChatId) return null;
  if (!data || !data.run_id || !data.approval_id) return null;
  if (!Array.isArray(data.actions) || data.actions.length === 0) return null;
  return {
    role: 'approval',
    // One run can pause several times (it keeps its run id): each pause has its own approval id.
    approvalId: data.approval_id,
    runId: data.run_id,
    chatId: frame.chat_id,
    actions: data.actions,
    expiresAt: data.expires_at || null,
    state: 'pending',
  };
}

/** Add the request, or refresh the one already shown for the same pause (a replay after reconnect). */
export function upsertApproval(messages, entry) {
  const index = messages.findIndex((m) => m.role === 'approval' && m.approvalId === entry.approvalId);
  if (index === -1) return [...messages, entry];
  // A request that was already decided stays decided.
  if (messages[index].state !== 'pending') return messages;
  const next = [...messages];
  next[index] = entry;
  return next;
}

const RESOLUTION_STATE = {
  approved: 'approved',
  denied: 'denied',
  auto_rejected: 'denied',
  expired: 'expired',
  superseded: 'superseded',
};

/** Apply an `approval_resolved` frame: any tab's decision (or expiry) closes the card everywhere. */
export function applyApprovalResolved(messages, frame) {
  const data = frame && frame.data;
  if (!data || !data.approval_id) return messages;
  const state = RESOLUTION_STATE[data.resolution] || 'denied';
  let changed = false;
  const next = messages.map((m) => {
    if (m.role === 'approval' && m.approvalId === data.approval_id && m.state === 'pending') {
      changed = true;
      return { ...m, state };
    }
    return m;
  });
  return changed ? next : messages;
}

/** True when the resolution means the agent carries on with its turn (so "typing" resumes). */
export const resumesTurn = (resolution) => resolution === 'approved' || resolution === 'denied';

/** One decision per action, all alike: the request is answered as a whole. */
export function decisionsFor(actions, type) {
  return actions.map(() => ({ type }));
}

/** True only for the shell tool (`execute`) with a command string. Other tools never count as commands. */
export const isCommand = (action) =>
  !!action && action.name === 'execute' && typeof ((action && action.args) || {}).command === 'string';

const FILE_TOOLS = new Set(['write_file', 'edit_file', 'delete']);
const TEAM_NOTE_TOOLS = new Set(['note_team_knowledge', 'update_team_knowledge', 'delete_team_knowledge']);

/** The kind of action, from the real tool name only: 'shell', 'file', 'document', 'git' or 'other'. */
export function kindOf(action) {
  const name = (action && action.name) || '';
  if (isCommand(action)) return 'shell';
  if (FILE_TOOLS.has(name)) return 'file';
  if (name === 'delete_document') return 'document';
  if (TEAM_NOTE_TOOLS.has(name)) return 'team_note';
  if (/(^|_)git_/.test(name)) return 'git';
  return 'other';
}

/** The target from structured arguments (file path, repository path or document name), '' when there is none. */
export function targetOf(action) {
  const args = (action && action.args) || {};
  for (const key of ['file_path', 'path', 'repo_path', 'document', 'team']) {
    if (typeof args[key] === 'string' && args[key]) return args[key];
  }
  return '';
}

/** The text to show for one action: the full command for `execute`, else the server's description. */
export function commandOf(action) {
  const args = (action && action.args) || {};
  if (isCommand(action)) return args.command;
  if (action && typeof action.description === 'string' && action.description.trim()) return action.description;
  const keys = Object.keys(args);
  return keys.length ? JSON.stringify(args, null, 2) : action?.description || action?.name || '';
}

/**
 * Keep the open chat's still-pending approval cards when its history loads: the replayed request can
 * arrive before the history fetch returns, and the fetch result must not wipe it. No duplicates.
 */
export function withPendingApprovals(history, current, chatId) {
  const have = new Set(history.filter((m) => m.role === 'approval').map((m) => m.approvalId));
  const keep = (current || []).filter(
    (m) => m.role === 'approval' && m.state === 'pending' && m.chatId === chatId && !have.has(m.approvalId)
  );
  return keep.length ? [...history, ...keep] : history;
}

const HIDDEN = /[\p{Cc}\p{Cf}]/gu;
const KEEP = new Set(['\n', '\t']);

/**
 * Make every control / format character (Unicode Cc and Cf: bidi overrides, zero-width characters,
 * carriage returns...) visible as `\u{202E}`, except newline and tab. `hidden` says if any was found.
 */
export function revealHidden(text) {
  const source = typeof text === 'string' ? text : String(text ?? '');
  let hidden = false;
  const shown = source.replace(HIDDEN, (ch) => {
    if (KEEP.has(ch)) return ch;
    hidden = true;
    return `\\u{${ch.codePointAt(0).toString(16).toUpperCase()}}`;
  });
  return { text: shown, hidden };
}

/** Arguments other than the command (for example `timeout`), as `key: value` lines; '' when none. */
export function extraArgsOf(action) {
  const args = (action && action.args) || {};
  if (!isCommand(action)) return ''; // the whole argument object is already the command text
  return Object.keys(args)
    .filter((key) => key !== 'command')
    .map((key) => `${key}: ${typeof args[key] === 'string' ? args[key] : JSON.stringify(args[key])}`)
    .join('\n');
}
