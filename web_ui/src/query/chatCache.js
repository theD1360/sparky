import { DEFAULT_CHAT_NAME } from '../components/chat/chatTitle';

/**
 * Pure cache transforms for the chat list (`qk.chats.active(userId)` and `qk.chats.archived(userId)`: arrays of
 * chat rows). The mutation hooks, the first-message flow in App.js and the tests all use these, so
 * there is one definition of "what the list looks like after X".
 */

/** How long a provisional row survives a refetch that does not list it yet (ms). */
export const OPTIMISTIC_ROW_TTL_MS = 60 * 1000;

const asList = (list) => (Array.isArray(list) ? list : []);

export const renameInList = (list, chatId, name) =>
  asList(list).map((c) => (c.chat_id === chatId ? { ...c, chat_name: name } : c));

export const removeFromList = (list, chatId) => asList(list).filter((c) => c.chat_id !== chatId);

export const setModelInList = (list, chatId, model) =>
  asList(list).map((c) => (c.chat_id === chatId ? { ...c, model } : c));

export const setLearningInList = (list, chatId, enabled) =>
  asList(list).map((c) => (c.chat_id === chatId ? { ...c, learning_enabled: enabled } : c));

/** Whether Sparky learns from this chat; on unless the server says otherwise (also for an unknown chat). */
export const isLearningEnabled = (chat) => !chat || chat.learning_enabled !== false;

/** Tooltip text for the "not learning" indicator in the chat header. */
export const LEARNING_OFF_HELP =
  "Sparky won't learn from this chat. What it already learned stays; delete it from the Brain to remove it.";

/** The provisional row for a chat whose first message was just sent. */
export const optimisticChatRow = (chatId, at = new Date().toISOString()) => ({
  chat_id: chatId,
  chat_name: DEFAULT_CHAT_NAME,
  updated_at: at,
  archived: false,
  optimistic: true,
});

/** Add a provisional row unless the chat is already listed. */
export const addOptimisticRow = (list, chatId, at) =>
  asList(list).some((c) => c.chat_id === chatId) ? asList(list) : [optimisticChatRow(chatId, at), ...asList(list)];

/**
 * Result of a list fetch, merged with what the cache already had: a provisional row the server does
 * not list yet is kept for a short while, so a refetch that races the chat's creation (a window focus,
 * an event) cannot make the just-started chat flicker out of the sidebar. The server row replaces it
 * as soon as it shows up.
 */
export function mergeServerChats(serverChats, previous, now = Date.now()) {
  const server = asList(serverChats);
  const known = new Set(server.map((c) => c.chat_id));
  const keep = asList(previous).filter((c) => {
    if (!c.optimistic || known.has(c.chat_id)) return false;
    const at = Date.parse(c.updated_at);
    return Number.isNaN(at) || now - at < OPTIMISTIC_ROW_TTL_MS;
  });
  return keep.length ? [...keep, ...server] : server;
}

/** Change some fields of one row, leaving the rest of the list alone. */
export const patchRow = (list, chatId, fields) =>
  asList(list).map((c) => (c.chat_id === chatId ? { ...c, ...fields } : c));

/** Put a row back at `index` (clamped); a no-op when the chat is already listed. */
export function insertRow(list, row, index = 0) {
  const current = asList(list);
  if (current.some((c) => c.chat_id === row.chat_id)) return current;
  const at = Math.max(0, Math.min(index, current.length));
  return [...current.slice(0, at), row, ...current.slice(at)];
}

/** The row and its position, or null when the chat is not in the list (or the list is not loaded). */
export function findRow(list, chatId) {
  if (!Array.isArray(list)) return null;
  const index = list.findIndex((c) => c.chat_id === chatId);
  return index < 0 ? null : { row: list[index], index };
}

/** Drop a provisional row (the start was cancelled); a real server row with the same id stays. */
export const removeOptimisticRow = (list, chatId) =>
  asList(list).filter((c) => !(c.chat_id === chatId && c.optimistic));
