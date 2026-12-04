let region = null;
let clearTimer = null;

/**
 * Announce a short message to screen readers through ONE shared polite live region
 * (created on first use, visually hidden). Replaces per-control status spans.
 */
export function announce(message) {
  if (typeof document === 'undefined') return;
  if (!region || !document.body.contains(region)) {
    region = document.createElement('div');
    region.setAttribute('role', 'status');
    region.setAttribute('aria-live', 'polite');
    region.setAttribute('aria-atomic', 'true');
    Object.assign(region.style, {
      position: 'absolute',
      width: '1px',
      height: '1px',
      margin: '-1px',
      padding: '0',
      overflow: 'hidden',
      clip: 'rect(0 0 0 0)',
      whiteSpace: 'nowrap',
      border: '0',
    });
    document.body.appendChild(region);
  }
  // Clear first so repeating the same message is announced again.
  region.textContent = '';
  setTimeout(() => {
    if (region) region.textContent = message;
  }, 50);
  clearTimeout(clearTimer);
  clearTimer = setTimeout(() => {
    if (region) region.textContent = '';
  }, 2000);
}
