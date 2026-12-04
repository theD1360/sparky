/** Name the server gives a chat until it generates a real title from the first exchange. */
export const DEFAULT_CHAT_NAME = 'New Chat';

const FALLBACK_TITLE = 'New chat';
const MAX_TITLE_CHARS = 200; // generous; the UI ellipsises with CSS

/**
 * Provisional, display-only title for a chat whose server-side name is still "New Chat":
 * the first line of the first user message without the /research prefix.
 * Never sent to the server.
 */
export function provisionalTitle(text) {
  const raw = String(text || '');
  if (/^\s*\[Attached \d+ files?:/.test(raw)) return FALLBACK_TITLE;
  const firstLine = raw
    .replace(/^\s*\/research\s+/i, '')
    .split('\n')[0]
    .trim();
  return firstLine.substring(0, MAX_TITLE_CHARS) || FALLBACK_TITLE;
}
