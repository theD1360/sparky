import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchUserChats } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';
import { mergeServerChats } from '../chatCache';

const EMPTY = [];

/** The archived list asks for a bigger page: the route has no archived-only filter, so active rows share it. */
const ARCHIVED_PAGE_SIZE = 500;

/**
 * The signed-in user's chats as two queries (so archived chats never push active ones out of the
 * server's page): `active` always, `archived` from the first time `archivedOpen` is true on, then kept
 * fresh by invalidations. Both live under the qk.chats.all(userId) prefix.
 * Disabled until there is a user and a token (the home page is public).
 */
export function useChats({ archivedOpen = false } = {}) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  const queryClient = useQueryClient();
  const enabled = Boolean(userId && token);

  // Once the archived section has been opened it keeps refreshing, even while collapsed again.
  const [archivedWanted, setArchivedWanted] = useState(false);
  if (archivedOpen && !archivedWanted) setArchivedWanted(true);

  const activeQuery = useQuery({
    queryKey: qk.chats.active(userId),
    enabled,
    queryFn: async () => {
      const data = await fetchUserChats(userId, false);
      const rows = ((data && data.chats) || []).filter((c) => !c.archived);
      return mergeServerChats(rows, queryClient.getQueryData(qk.chats.active(userId)));
    },
  });

  const archivedQuery = useQuery({
    queryKey: qk.chats.archived(userId),
    enabled: enabled && archivedWanted,
    queryFn: async () => {
      const data = await fetchUserChats(userId, true, ARCHIVED_PAGE_SIZE);
      return ((data && data.chats) || []).filter((c) => c.archived);
    },
  });

  return {
    ...activeQuery,
    active: activeQuery.data || EMPTY,
    archived: archivedQuery.data || EMPTY,
    archivedQuery,
  };
}
