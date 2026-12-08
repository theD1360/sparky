import { nestSubAgents } from '../components/chat/nestSubAgents';
import { subAgentInfo } from '../components/chat/subAgentInfo';
import { approvalDomId, stepDomId, subAgentDomId } from '../components/chat/domIds';
import { kindOf, revealHidden, targetOf } from '../components/chat/approval';

export const MAX_RAIL_FILES = 30;

// Tools that take `file_path` (stock Deep Agents), and what they do to the file.
const FILE_TOOLS = { read_file: 'read', write_file: 'written', edit_file: 'written', delete: 'deleted' };


const TODO_STATUSES = new Set(['pending', 'in_progress', 'completed']);

const nameOf = (m) => m.toolName || m.toolData?.name || m.toolData?.use?.name;
const argsOf = (m) => {
  const args = m.args || m.toolData?.args || m.toolData?.use?.args;
  return args && typeof args === 'object' ? args : {};
};
const isCall = (m) => (m.role === 'tool' || m.role === 'tool_use') && !!nameOf(m);

/** The latest `write_todos` list of the top-level agent: [{content, status}] or null. */
function deriveProgress(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (!isCall(m) || m.parentCallId || nameOf(m) !== 'write_todos') continue;
    const todos = argsOf(m).todos;
    if (!Array.isArray(todos)) continue;
    const items = todos
      .filter((t) => t && typeof t.content === 'string' && t.content.trim())
      .map((t) => ({ content: t.content, status: TODO_STATUSES.has(t.status) ? t.status : 'pending' }));
    return items.length ? items : null;
  }
  return null;
}

/**
 * Changes whenever a top-level `note_plan_step` or `write_todos` call has its result, so the plan the chat
 * is running is read again (its steps and statuses are saved by those calls). Only finished calls count.
 */
function derivePlanSignature(messages) {
  const parts = [];
  messages.forEach((m) => {
    if (m.role !== 'tool' || m.parentCallId || !nameOf(m)) return;
    const name = nameOf(m);
    if (name === 'note_plan_step') {
      const a = argsOf(m);
      parts.push(`n${String(a.step || '').length}${String(a.status || '-')[0]}`);
    } else if (name === 'write_todos') {
      parts.push('w');
    }
  });
  return parts.length ? `${parts.length}:${parts.join('')}` : '';
}

/**
 * One row per `task` call (nested ones included), in order of the calls. `nested` is the transcript
 * already folded by nestSubAgents (computed here when not given).
 */
function deriveSubAgents(messages, active, nested) {
  const rows = [];
  const visit = (entries) => {
    entries.forEach((e) => {
      if (e.role !== 'subagent') return;
      const info = subAgentInfo(e, active);
      rows.push({
        callId: info.callId,
        name: info.label,
        description: info.description,
        status: info.status,
        steps: info.stepCount,
        targetId: subAgentDomId(info.callId),
      });
      visit(e.children);
    });
  };
  visit(nested || nestSubAgents(messages));
  return rows;
}

/** De-duplicated file paths, most recently touched first, capped; plus attachments. */
function deriveFiles(messages) {
  const byPath = new Map();
  messages.forEach((m, index) => {
    if (!isCall(m)) return;
    const kind = FILE_TOOLS[nameOf(m)];
    const path = kind && argsOf(m).file_path;
    if (!path || typeof path !== 'string') return;
    const prev = byPath.get(path);
    // A change outranks a read for the marker; the click goes to the latest step either way.
    const merged = prev && prev.kind !== 'read' && kind === 'read' ? prev.kind : kind;
    byPath.set(path, { path, kind: merged, index, targetId: m.callId ? stepDomId(m.callId) : null });
  });
  return [...byPath.values()]
    .sort((a, b) => b.index - a.index)
    .slice(0, MAX_RAIL_FILES)
    .map(({ path, kind, targetId }) => ({ path, kind, targetId }));
}

function deriveAttachments(messages) {
  const seen = new Set();
  const out = [];
  messages.forEach((m) => {
    if (!Array.isArray(m.attachments)) return;
    m.attachments.forEach((file) => {
      const name = file && file.name;
      if (!name) return;
      const key = file.file_id || name;
      if (seen.has(key)) return;
      seen.add(key);
      out.push({ name, fileId: file.file_id || null });
    });
  });
  return out;
}

function deriveFindings(messages) {
  const out = [];
  messages.forEach((m) => {
    if (!isCall(m) || nameOf(m) !== 'note_finding') return;
    const title = argsOf(m).title;
    if (typeof title !== 'string' || !title.trim()) return;
    out.push({ title: title.trim(), targetId: m.callId ? stepDomId(m.callId) : null });
  });
  return out;
}

const KIND_LABEL = { shell: 'Shell command', file: 'File change', git: 'Git action', document: 'Delete document', other: 'Action' };

function deriveApprovals(messages) {
  return messages
    .filter((m) => m.role === 'approval' && m.state === 'pending' && m.approvalId)
    .map((m) => {
      const action = (m.actions && m.actions[0]) || {};
      const kind = kindOf(action);
      // The command itself is not shown here (a clipped command could hide the rest); the card has it.
      const target = kind === 'shell' ? '' : revealHidden(targetOf(action)).text;
      const kindLabel = KIND_LABEL[kind] || KIND_LABEL.other;
      const label = target ? `${kindLabel}: ${target}` : kindLabel;
      const more = (m.actions || []).length > 1 ? ` (+${m.actions.length - 1})` : '';
      return { approvalId: m.approvalId, label: `${label}${more}`, targetId: approvalDomId(m.approvalId) };
    });
}

/**
 * Everything the chat rail shows, derived from the transcript entries (`chatMessages`):
 * { progress (the latest write_todos list), planSignature, subagents, files, attachments, findings, approvals }. Identifiers only come from the
 * entries themselves; `active` says the turn is still running; `nested` is the result of
 * nestSubAgents(messages) when the caller already has it (shared with the transcript).
 */
export function deriveRail(messages, { active = false, nested = null } = {}) {
  const list = Array.isArray(messages) ? messages.filter(Boolean) : [];
  return {
    progress: deriveProgress(list),
    planSignature: derivePlanSignature(list),
    subagents: deriveSubAgents(list, active, nested),
    files: deriveFiles(list),
    attachments: deriveAttachments(list),
    findings: deriveFindings(list),
    approvals: deriveApprovals(list),
  };
}
