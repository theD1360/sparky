import { extractResult } from './ToolMessage';

const PLAN_ID = /plan_id:\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i;
const TOOL_ROLES = new Set(['tool', 'tool_use', 'tool_result']);

const nameOf = (m) => m.toolName || m.toolData?.name || m.toolData?.use?.name;

const resultText = (m) => {
  const raw = m.role === 'tool' ? m.result : m.role === 'tool_result' ? m.text : undefined;
  if (raw === undefined || raw === null) return '';
  const extracted = extractResult(raw, m.toolData);
  return typeof extracted === 'string' ? extracted : JSON.stringify(extracted);
};

/**
 * The plans a run of tool messages saved: one `{ planId, callId, args }` per successful `save_plan` result
 * (the result carries a `plan_id:` line). `args` are the call's own arguments, shown until the plan loads.
 */
export function planRefs(messages) {
  const seen = new Set();
  const out = [];
  (messages || []).forEach((m) => {
    if (!m || !TOOL_ROLES.has(m.role) || nameOf(m) !== 'save_plan') return;
    const match = PLAN_ID.exec(resultText(m));
    if (!match) return;
    const planId = match[1].toLowerCase();
    if (seen.has(planId)) return;
    seen.add(planId);
    const args = m.args || m.toolData?.args || m.toolData?.use?.args;
    out.push({ planId, callId: m.callId || null, args: args && typeof args === 'object' ? args : {} });
  });
  return out;
}
