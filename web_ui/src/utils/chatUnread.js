/**
 * Pure helpers for the sidebar's unread indicator. The server derives `unread_count` and `unread` for
 * every chat row (assistant messages saved after the user last viewed the chat); nothing here guesses
 * from message content.
 */

/** Delay before the open chat is marked read, so a streaming turn causes at most one POST (ms). */
export const MARK_READ_DEBOUNCE_MS = 600;

export const UNREAD_LABEL = 'Unread messages';

export const unreadCountOf = (chat) => {
  const n = chat && Number(chat.unread_count);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
};

/** Whether the row shows the indicator; the open chat never does (it is being read). */
export const isChatUnread = (chat, openChatId = null) =>
  Boolean(chat) && !chat.optimistic && chat.chat_id !== openChatId && unreadCountOf(chat) > 0;

/** The count badge text: nothing for a single message, "9+" from ten on. */
export const badgeText = (count) => (count > 9 ? '9+' : count > 1 ? String(count) : '');

/** Number of chats with an unread message (the open one excluded). */
export const unreadChatCount = (chats, openChatId = null) =>
  (Array.isArray(chats) ? chats : []).filter((c) => isChatUnread(c, openChatId)).length;

/** The document title: "(2) Sparky" while 2 chats have unread messages. */
export const titleWithUnread = (base, count) => (count > 0 ? `(${count > 9 ? '9+' : count}) ${base}` : base);

/** True when the tab is on screen and has focus. `doc` is the document (a fake in tests). */
export function isAttentive(doc) {
  if (!doc || doc.visibilityState !== 'visible') return false;
  return typeof doc.hasFocus === 'function' ? doc.hasFocus() : true;
}

/** Whether the open chat should be marked read now. `inFlight` is true while its POST is pending. */
export const shouldMarkRead = ({ chat, openChatId, attentive, inFlight = false }) =>
  Boolean(chat) && !chat.optimistic && chat.chat_id === openChatId && attentive && !inFlight && unreadCountOf(chat) > 0;

/**
 * Chats that got a new message from Sparky between two list fetches: `unread_count` went up. The first
 * fetch (`prev` null) and chats not in `prev` produce nothing, so loading the app never toasts what was
 * already there. The open chat is skipped while the tab is attentive (the user is looking at it);
 * with the tab hidden the chat just stays unread and no toast is shown for it later. `ignore` is a set of
 * chat ids whose rise came from the user ("Mark as unread").
 */
export function newMessageChats(prev, next, { openChatId = null, attentive = true, ignore = null } = {}) {
  if (!Array.isArray(prev) || !Array.isArray(next)) return [];
  const before = new Map(prev.map((c) => [c.chat_id, unreadCountOf(c)]));
  return next.filter((c) => {
    if (c.optimistic || c.archived || !before.has(c.chat_id)) return false;
    if (c.chat_id === openChatId || (ignore && ignore.has(c.chat_id))) return false;
    if (!attentive) return false;
    return unreadCountOf(c) > before.get(c.chat_id);
  });
}

/** Toast text: the chat name for one chat, a count for several. */
export function newMessageToastText(chats, titleOf = (c) => c.chat_name) {
  if (!chats.length) return '';
  if (chats.length === 1) return `New message in ${titleOf(chats[0])}`;
  return `New messages in ${chats.length} chats`;
}
