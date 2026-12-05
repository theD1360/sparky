import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Snackbar } from '@mui/material';
import { useChats } from '../../query/hooks/useChats';
import { stackedSnackbarSx, toastAlertSx } from '../common/ToastStack';
import { useMarkChatRead } from '../../query/hooks/useChatMutations';
import {
  MARK_READ_DEBOUNCE_MS,
  isAttentive,
  newMessageChats,
  newMessageToastText,
  shouldMarkRead,
  titleWithUnread,
  unreadChatCount,
} from '../../utils/chatUnread';

/** Chat ids whose unread state the user set themselves ("Mark as unread"): never toasted. */
const userMarked = new Map();
export const suppressToastFor = (chatId, ms = 15000) => userMarked.set(chatId, Date.now() + ms);
const suppressedIds = () => {
  const now = Date.now();
  userMarked.forEach((until, id) => until < now && userMarked.delete(id));
  return new Set(userMarked.keys());
};

/**
 * Chats the user explicitly marked unread while looking at them: not auto-marked read again until the
 * user leaves the chat and comes back, or a new message arrives (the unread count rises past the count
 * seen right after the mark). chatId -> that baseline count (null until first seen).
 */
const held = new Map();
export const holdUnread = (chatId) => held.set(chatId, null);
export const clearHolds = () => held.clear();

/** True while the tab is visible and focused; follows visibility and focus changes. */
export function useAttentive() {
  const [attentive, setAttentive] = useState(() => isAttentive(document));
  useEffect(() => {
    const update = () => setAttentive(isAttentive(document));
    document.addEventListener('visibilitychange', update);
    window.addEventListener('focus', update);
    window.addEventListener('blur', update);
    return () => {
      document.removeEventListener('visibilitychange', update);
      window.removeEventListener('focus', update);
      window.removeEventListener('blur', update);
    };
  }, []);
  return attentive;
}

/**
 * Marks the open chat read: when it has unread messages and the tab is visible and focused, after a short
 * quiet period (so a streaming turn causes one request, not one per refetch).
 */
export function useMarkOpenChatRead({ chats, openChatId, attentive }) {
  const { mutate, isPending } = useMarkChatRead();
  const pendingRef = useRef(false);
  pendingRef.current = isPending;
  const chat = openChatId ? chats.find((c) => c.chat_id === openChatId) : null;
  const count = chat ? chat.unread_count : 0;
  if (openChatId && held.has(openChatId) && count > 0) {
    const baseline = held.get(openChatId);
    if (baseline === null) held.set(openChatId, count);
    else if (count > baseline) held.delete(openChatId); // a new message: back to normal
  }
  const holding = Boolean(openChatId) && held.has(openChatId);
  const due = shouldMarkRead({ chat, openChatId, attentive }) && !holding;

  // Leaving the chat ends the hold; coming back marks it read as usual.
  useEffect(() => () => {
    if (openChatId) held.delete(openChatId);
  }, [openChatId]);

  useEffect(() => {
    if (!due) return undefined;
    const timer = setTimeout(() => {
      if (!pendingRef.current) mutate({ chatId: openChatId });
    }, MARK_READ_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [due, count, openChatId, mutate]);
}

/**
 * Mounted once in the app shell: marks the open chat read, shows a toast when Sparky writes in a chat
 * that is not open, and puts the unread chat count in the document title.
 * `onOpenChat(chatId)` navigates; `getChatTitle(chat)` names a chat.
 */
function ChatUnreadManager({ openChatId, onOpenChat, getChatTitle }) {
  const { active: chats, isSuccess, dataUpdatedAt } = useChats();
  const attentive = useAttentive();
  const [toast, setToast] = useState(null); // { text, chatId (single chat only), key }
  const [open, setOpen] = useState(false);
  const previous = useRef(null);
  const latest = useRef({ openChatId, attentive, getChatTitle });
  latest.current = { openChatId, attentive, getChatTitle };

  useMarkOpenChatRead({ chats, openChatId, attentive });

  // Diff each fresh list against the one before it; the first load only records.
  useEffect(() => {
    if (!isSuccess) return;
    const fresh = newMessageChats(previous.current, chats, {
      openChatId: latest.current.openChatId,
      attentive: latest.current.attentive,
      ignore: suppressedIds(),
    });
    previous.current = chats;
    if (fresh.length) {
      const text = newMessageToastText(fresh, latest.current.getChatTitle);
      setToast({ text, chatId: fresh.length === 1 ? fresh[0].chat_id : null, key: Date.now() });
      setOpen(true);
    }
    // dataUpdatedAt: a refetch that returns equal data must not re-run the diff against itself
  }, [chats, isSuccess, dataUpdatedAt]);

  const unreadChats = unreadChatCount(chats, attentive ? openChatId : null);
  useEffect(() => {
    const base = document.title.replace(/^\((?:\d+|9\+)\)\s+/, '');
    document.title = titleWithUnread(base, unreadChats);
    return () => {
      document.title = base;
    };
  }, [unreadChats]);

  const close = useCallback((event, reason) => {
    if (reason === 'clickaway') return;
    setOpen(false);
  }, []);

  return (
    <Snackbar
      key={toast ? toast.key : 'none'}
      open={Boolean(toast) && open}
      autoHideDuration={6000}
      onClose={close}
      sx={stackedSnackbarSx}
    >
      {toast ? (
        <Alert
          role="status"
          severity="info"
          variant="outlined"
          sx={toastAlertSx}
          action={
            <>
              {toast.chatId && (
                <Button
                  size="small"
                  color="inherit"
                  onClick={() => {
                    setOpen(false);
                    onOpenChat(toast.chatId);
                  }}
                >
                  Open chat
                </Button>
              )}
              <Button size="small" color="inherit" aria-label="Dismiss" onClick={() => setOpen(false)}>
                Dismiss
              </Button>
            </>
          }
        >
          {toast.text}
        </Alert>
      ) : undefined}
    </Snackbar>
  );
}

export default ChatUnreadManager;
