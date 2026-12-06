import { TOOL_ROLES } from './groupMessages';

const GENERIC = 'sub-agent';

/** "general-purpose" -> "General-purpose", "deep_researcher" -> "Deep researcher". */
export function friendlyAgentName(raw) {
  const text = typeof raw === 'string' ? raw.replace(/_/g, ' ').trim() : '';
  if (!text) return 'Sub-agent';
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The arguments of a `task` call, whichever shape the entry has (tool_use, tool). */
export function taskArgs(task) {
  const args = task.args || task.toolData?.args || task.toolData?.use?.args;
  return args && typeof args === 'object' ? args : {};
}

/** "7s", "1m 05s", "2h 03m". */
export function formatElapsed(ms) {
  if (!Number.isFinite(ms) || ms < 0) return '';
  const total = Math.floor(ms / 1000);
  if (total < 60) return `${total}s`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes}m ${String(total % 60).padStart(2, '0')}s`;
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
}

/**
 * What a sub-agent card (and the rail) shows about a `subagent` entry from nestSubAgents.
 * `active` says the turn is still running: an unanswered `task` call is only "running" then.
 * status: 'running' | 'done' | 'failed' | 'stopped' (no report and the turn is over).
 */
export function subAgentInfo(entry, active) {
  const { task, children } = entry;
  const args = taskArgs(task);
  const named = children.find((c) => c.agent);
  const rawName = (named && named.agent) || args.subagent_type || GENERIC;
  let status;
  if (task.role === 'tool') status = (task.toolData?.result?.status || task.status) === 'error' ? 'failed' : 'done';
  else status = active ? 'running' : 'stopped';
  const steps = children.filter((c) => TOOL_ROLES.has(c.role) || c.role === 'subagent');
  const running = status === 'running' ? [...steps].reverse().find((c) => c.role === 'tool_use' || (c.role === 'subagent' && c.task.role === 'tool_use')) : null;
  const runningTool = running && (running.role === 'subagent' ? running.task : running);
  return {
    callId: entry.callId,
    name: rawName,
    label: friendlyAgentName(rawName),
    description: typeof args.description === 'string' ? args.description : '',
    status,
    stepCount: steps.length,
    runningToolName: runningTool ? runningTool.toolData?.name || runningTool.toolName || null : null,
    startedAt: task.startedAt,
    endedAt: task.endedAt,
    report: task.role === 'tool' && typeof task.result === 'string' ? task.result : '',
  };
}
