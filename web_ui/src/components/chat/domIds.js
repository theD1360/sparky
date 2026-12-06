// DOM ids of the transcript entries the chat rail scrolls to.
export const stepDomId = (callId) => `step-${callId}`;
export const subAgentDomId = (callId) => `subagent-${callId}`;
export const approvalDomId = (approvalId) => `approval-${approvalId}`;

/**
 * Scroll the element with this id into view and focus it. The element may not exist yet (the group that
 * holds it is opening), so this retries for a few frames.
 */
export function scrollToDomId(id, attempts = 10) {
  const el = document.getElementById(id);
  if (el) {
    const reduce = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' });
    if (typeof el.focus === 'function') el.focus({ preventScroll: true });
    return;
  }
  if (attempts > 0) requestAnimationFrame(() => scrollToDomId(id, attempts - 1));
}
