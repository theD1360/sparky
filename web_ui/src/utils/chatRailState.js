import { useCallback, useState } from 'react';

// Whether the chat rail is open, remembered per browser (see preferredModel.js for the same pattern).
const KEY = 'sparky_chat_rail_open';

/** The saved choice: true, false, or null when the user never chose. */
export function readRailOpen() {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === 'open' ? true : value === 'closed' ? false : null;
  } catch (error) {
    return null;
  }
}

export function writeRailOpen(open) {
  try {
    window.localStorage.setItem(KEY, open ? 'open' : 'closed');
  } catch (error) {
    // Storage unavailable (private mode, quota): the choice just won't persist.
  }
}

/**
 * Open state of the desktop rail: the saved choice, else open on a wide screen (`defaultOpen`).
 * `toggle` flips what is shown and saves it.
 */
export function useRailOpen(defaultOpen) {
  const [saved, setSaved] = useState(readRailOpen);
  const open = saved === null ? defaultOpen : saved;
  const toggle = useCallback(() => {
    const next = !open;
    writeRailOpen(next);
    setSaved(next);
  }, [open]);
  return [open, toggle];
}
