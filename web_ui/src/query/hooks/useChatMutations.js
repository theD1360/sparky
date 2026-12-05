import { useMutation, useQueryClient } from '@tanstack/react-query';
import { updateChatName, archiveChat, unarchiveChat, deleteChat, updateChatModel, setChatLearning, setChatSpeaker, setChatRead } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';
import { cleanSpeaker, findRow, insertRow, patchRow, removeFromList } from '../chatCache';

/**
 * Builds a mutation that edits the chat lists optimistically, undoes just its own edit if the server
 * refuses, and refetches both lists when it settles (so the server's version always wins in the end).
 *
 * The undo is an inverse edit of this chat's row, never a restore of a whole-list snapshot: another
 * mutation may have edited other rows while this one was in flight, and that must survive.
 *
 * One of:
 *  - `patch(variables)`: fields to change on the row (rename, model); undone by writing the old values back
 *  - `remove: true`: the row leaves the lists; undone by putting it back at its old position
 *  - `archive: boolean`: the row moves to the other list (`archived` set to the flag); undone by moving it back
 */
function useOptimisticChatMutation({ request, patch, remove, archive, afterSuccess }) {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const queryClient = useQueryClient();
  const activeKey = qk.chats.active(userId);
  const archivedKey = qk.chats.archived(userId);
  const edit = (key, fn) => queryClient.setQueryData(key, (list) => (Array.isArray(list) ? fn(list) : list));

  return useMutation({
    mutationFn: (variables) => request(userId, variables),
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: qk.chats.all(userId) });
      const { chatId } = variables;
      // Where the row is right now, per list (null when absent or the list is not loaded).
      const inActive = findRow(queryClient.getQueryData(activeKey), chatId);
      const inArchived = findRow(queryClient.getQueryData(archivedKey), chatId);
      const found = inActive || inArchived;
      const context = { chatId, inActive, inArchived, previousFields: null };

      if (patch) {
        const fields = patch(variables);
        context.previousFields = {};
        Object.keys(fields).forEach((name) => {
          context.previousFields[name] = found ? found.row[name] : undefined;
        });
        edit(activeKey, (list) => patchRow(list, chatId, fields));
        edit(archivedKey, (list) => patchRow(list, chatId, fields));
      } else if (remove) {
        edit(activeKey, (list) => removeFromList(list, chatId));
        edit(archivedKey, (list) => removeFromList(list, chatId));
      } else if (archive !== undefined && found) {
        const moved = { ...found.row, archived: archive };
        edit(activeKey, (list) => removeFromList(list, chatId));
        edit(archivedKey, (list) => removeFromList(list, chatId));
        // The destination only gets the row if it is loaded; otherwise the settle refetch fills it.
        edit(archive ? archivedKey : activeKey, (list) => insertRow(list, moved, 0));
      }
      return context;
    },
    onError: (error, variables, context) => {
      if (!context) return;
      const { chatId, inActive, inArchived, previousFields } = context;
      if (patch) {
        edit(activeKey, (list) => patchRow(list, chatId, previousFields));
        edit(archivedKey, (list) => patchRow(list, chatId, previousFields));
      } else if (remove) {
        if (inActive) edit(activeKey, (list) => insertRow(list, inActive.row, inActive.index));
        if (inArchived) edit(archivedKey, (list) => insertRow(list, inArchived.row, inArchived.index));
      } else if (archive !== undefined) {
        edit(archive ? archivedKey : activeKey, (list) => removeFromList(list, chatId));
        if (inActive) edit(activeKey, (list) => insertRow(list, inActive.row, inActive.index));
        if (inArchived) edit(archivedKey, (list) => insertRow(list, inArchived.row, inArchived.index));
      }
    },
    onSuccess: (data, variables) => {
      if (afterSuccess) afterSuccess(queryClient, userId, variables);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.chats.all(userId) }),
  });
}

/** mutate({ chatId, name }) */
export const useRenameChat = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId, name }) => updateChatName(userId, chatId, name),
    patch: ({ name }) => ({ chat_name: name }),
  });

/** mutate({ chatId }) */
export const useArchiveChat = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId }) => archiveChat(userId, chatId),
    archive: true,
  });

/** mutate({ chatId }) */
export const useUnarchiveChat = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId }) => unarchiveChat(userId, chatId),
    archive: false,
  });

/** mutate({ chatId }); the chat's per-chat cache entries go with it. */
export const useDeleteChat = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId }) => deleteChat(userId, chatId),
    remove: true,
    afterSuccess: (queryClient, userId, { chatId }) =>
      queryClient.removeQueries({ queryKey: qk.chat(userId, chatId) }),
  });

/** mutate({ chatId, model }) */
export const useSetChatModel = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId, model }) => updateChatModel(userId, chatId, model),
    patch: ({ model }) => ({ model }),
  });

/** mutate({ chatId, enabled }): turn learning from this chat on or off. */
export const useSetChatLearning = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId, enabled }) => setChatLearning(userId, chatId, enabled),
    patch: ({ enabled }) => ({ learning_enabled: enabled }),
  });

/** mutate({ chatId, speaker }): name who is talking when it is not the owner (null/'' clears it). */
export const useSetChatSpeaker = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId, speaker }) => setChatSpeaker(userId, chatId, speaker),
    patch: ({ speaker }) => ({ speaker: cleanSpeaker(speaker) || null }),
  });

/** mutate({ chatId }): the user viewed the chat. The indicator clears at once and comes back if the server refuses. */
export const useMarkChatRead = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId }) => setChatRead(userId, chatId, false),
    patch: () => ({ unread_count: 0, unread: false }),
  });

/** mutate({ chatId }): "Mark as unread". */
export const useMarkChatUnread = () =>
  useOptimisticChatMutation({
    request: (userId, { chatId }) => setChatRead(userId, chatId, true),
    patch: () => ({ unread_count: 1, unread: true }),
  });
