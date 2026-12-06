import { TOOL_ROLES } from './groupMessages';

/** The `task` tool starts a sub-agent. */
export const TASK_TOOL = 'task';

const toolNameOf = (m) => m.toolName || m.toolData?.name || m.toolData?.use?.name;

/** True for a transcript entry that is a call of the `task` tool with a known call id. */
export const isTaskCall = (m) => TOOL_ROLES.has(m.role) && m.role !== 'tool_result' && !!m.callId && toolNameOf(m) === TASK_TOOL;

const sameList = (a, b) => a.length === b.length && a.every((m, i) => m === b[i]);

/**
 * Fold the entries a sub-agent produced into its `task` call.
 *
 * Returns the transcript without those entries, in which every `task` call is replaced by one
 * `{ role: 'subagent', callId, task, children }` entry: `task` is the call itself (a `tool_use` while it
 * runs, a `tool` once its report arrived) and `children` are the entries whose `parentCallId` is its
 * `callId`, in order (a nested `task` call becomes a `subagent` entry in turn). Entries whose parent is not
 * in the transcript, and entries without ids, stay where they are.
 *
 * Pass the previous result as `previous` to keep entries referentially stable when nothing in them changed.
 */
export function nestSubAgents(messages, previous = []) {
  const tasks = new Set();
  messages.forEach((m) => {
    if (isTaskCall(m)) tasks.add(m.callId);
  });
  if (tasks.size === 0) return messages;

  // Previous entries by call id, nested ones included.
  const prevByCall = new Map();
  const remember = (entry) => {
    if (entry.role !== 'subagent') return;
    prevByCall.set(entry.callId, entry);
    entry.children.forEach(remember);
  };
  previous.forEach(remember);

  const childrenOf = new Map();
  messages.forEach((m) => {
    if (m.parentCallId && tasks.has(m.parentCallId)) {
      if (!childrenOf.has(m.parentCallId)) childrenOf.set(m.parentCallId, []);
      childrenOf.get(m.parentCallId).push(m);
    }
  });

  const build = (task, seen) => {
    const raw = childrenOf.get(task.callId) || [];
    const children = raw.map((m) =>
      isTaskCall(m) && !seen.has(m.callId) ? build(m, new Set([...seen, m.callId])) : m
    );
    const prev = prevByCall.get(task.callId);
    return prev && prev.task === task && sameList(prev.children, children)
      ? prev
      : { role: 'subagent', callId: task.callId, task, children };
  };

  const out = [];
  messages.forEach((m) => {
    if (m.parentCallId && tasks.has(m.parentCallId)) return; // nested into its parent
    out.push(isTaskCall(m) ? build(m, new Set([m.callId])) : m);
  });
  return out;
}
