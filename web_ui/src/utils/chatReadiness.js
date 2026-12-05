/**
 * Per-chat readiness for chats that are created on the client (first message or first attached file).
 *
 * A chat is `pending` from begin() until the server acknowledges it (markReady) or the start is given up
 * on (reject: failed, cancelled or timed out). wait() returns a promise that resolves immediately if the
 * chat is already ready, rejects immediately if it already failed, and otherwise settles when the state
 * changes. Because the state is kept per chat (not only as a list of waiters), it does not matter whether
 * the acknowledgement arrives before or after somebody starts waiting, and several waiters on the same
 * chat (two files attached in quick succession) all settle together.
 *
 * Pure: no timers, no React, no network. The caller drives it from its own events and timeouts.
 */

export const STATUS_UNKNOWN = 'unknown';
export const STATUS_PENDING = 'pending';
export const STATUS_READY = 'ready';
export const STATUS_FAILED = 'failed';

/** Error a wait() rejects with. `code` is 'cancelled' or 'failed'. */
export class ChatStartError extends Error {
  constructor(message, code = 'failed') {
    super(message);
    this.name = 'ChatStartError';
    this.code = code;
  }
}

export function createChatReadiness() {
  // chatId -> { status, error, waiters: [{ resolve, reject }] }
  const chats = new Map();

  const settle = (chatId, status, error) => {
    const entry = chats.get(chatId) || { status: STATUS_UNKNOWN, error: null, waiters: [] };
    const waiters = entry.waiters;
    entry.status = status;
    entry.error = error || null;
    entry.waiters = [];
    chats.set(chatId, entry);
    waiters.forEach((w) => (status === STATUS_READY ? w.resolve(true) : w.reject(error)));
  };

  return {
    /** The chat is being created; waiters will wait for markReady / reject. Restarting a settled chat resets it. */
    begin(chatId) {
      const entry = chats.get(chatId);
      if (entry && entry.status === STATUS_PENDING) return;
      chats.set(chatId, { status: STATUS_PENDING, error: null, waiters: [] });
    },

    /** The server acknowledged the chat. Works whether or not anybody is waiting yet. */
    markReady(chatId) {
      const entry = chats.get(chatId);
      if (entry && entry.status === STATUS_FAILED) return; // a start we gave up on stays failed
      settle(chatId, STATUS_READY);
    },

    /** The start failed, was cancelled or timed out: every current and future waiter is rejected. */
    reject(chatId, reason = 'Cancelled', code = 'cancelled') {
      const entry = chats.get(chatId);
      if (!entry) return; // nothing was started for this chat
      if (entry.status === STATUS_FAILED) return;
      const error = reason instanceof Error ? reason : new ChatStartError(String(reason), code);
      settle(chatId, STATUS_FAILED, error);
    },

    status(chatId) {
      const entry = chats.get(chatId);
      return entry ? entry.status : STATUS_UNKNOWN;
    },

    /**
     * Resolves true when the chat is ready. A chat nobody started here (an existing chat) counts as ready.
     * Rejects with a ChatStartError when the start fails or is cancelled.
     */
    wait(chatId) {
      const entry = chats.get(chatId);
      if (!entry || entry.status === STATUS_READY) return Promise.resolve(true);
      if (entry.status === STATUS_FAILED) return Promise.reject(entry.error);
      return new Promise((resolve, reject) => {
        entry.waiters.push({ resolve, reject });
      });
    },

    /** Drop everything known about a chat (after it was left). Pending waiters are rejected as cancelled. */
    forget(chatId) {
      const entry = chats.get(chatId);
      if (!entry) return;
      if (entry.status === STATUS_PENDING) {
        const error = new ChatStartError('Cancelled', 'cancelled');
        entry.waiters.forEach((w) => w.reject(error));
      }
      chats.delete(chatId);
    },
  };
}
