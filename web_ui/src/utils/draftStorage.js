/**
 * The id of a file-first draft chat (a chat created by attaching a file, no message yet), kept in
 * sessionStorage so a later page load can delete it if the page went away without cleaning up.
 *
 * sessionStorage is copied by "Duplicate tab", so the id alone cannot tell a dead draft from the live
 * draft of the original tab. The record therefore carries `touchedAt`, which the page that owns the draft
 * refreshes while it is alive; only a record nobody has touched for a while counts as left over.
 */

export const DRAFT_STORAGE_KEY = 'sparky_draft_chat_id';
export const DRAFT_HEARTBEAT_MS = 10000;
export const DRAFT_STALE_MS = 45000;

/** The stored draft as { chatId, touchedAt }, or null. A plain-id value from an older build counts as stale. */
export function readDraft(storage = sessionStorage) {
  try {
    const raw = storage.getItem(DRAFT_STORAGE_KEY);
    if (!raw) return null;
    if (raw.charAt(0) !== '{') return { chatId: raw, touchedAt: 0 };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed.chatId !== 'string' || !parsed.chatId) return null;
    return { chatId: parsed.chatId, touchedAt: Number(parsed.touchedAt) || 0 };
  } catch (e) {
    return null;
  }
}

/** Store (or refresh) the draft. `touchedAt` 0 marks it as abandoned right away. */
export function writeDraft(chatId, touchedAt = Date.now(), storage = sessionStorage) {
  try {
    storage.setItem(DRAFT_STORAGE_KEY, JSON.stringify({ chatId, touchedAt }));
  } catch (e) {
    // sessionStorage unavailable: the draft just cannot be cleaned up after a reload
  }
}

/** Remove the stored draft; with `onlyChatId` only if it is still that chat's record. */
export function clearDraft(onlyChatId = null, storage = sessionStorage) {
  try {
    if (onlyChatId) {
      const current = readDraft(storage);
      if (!current || current.chatId !== onlyChatId) return;
    }
    storage.removeItem(DRAFT_STORAGE_KEY);
  } catch (e) {
    // ignore
  }
}

export function isStale(draft, now = Date.now()) {
  return Boolean(draft) && now - draft.touchedAt > DRAFT_STALE_MS;
}
