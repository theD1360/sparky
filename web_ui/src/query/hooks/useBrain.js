import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchBrainGraph, fetchBrainNode, deleteBrainNode, fetchOutsideView, queueOutsideView, fetchGrounding } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';
import { brainGraphParams } from '../../utils/brain';

/** Refresh interval of the map while the live connection is down (it is not polled otherwise). */
export const BRAIN_POLL_MS = 30000;

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/**
 * The whole map. `knowledge` resource events refetch it; while the socket is down it is polled instead.
 * The previous map stays on screen while a different setting (episodes, documents) loads. The result says which
 * settings it was fetched with (`include_episodes`, `include_documents`).
 */
export function useBrainGraph({ includeEpisodes = false, includeDocuments = false, socketUp = true } = {}) {
  const { userId, enabledBase } = useUserId();
  const params = brainGraphParams(includeEpisodes, includeDocuments);
  return useQuery({
    queryKey: qk.brainGraph(userId, params),
    enabled: enabledBase,
    queryFn: async () => ({ ...(await fetchBrainGraph(params)), include_episodes: params.include_episodes, include_documents: params.include_documents }),
    staleTime: 30000,
    placeholderData: keepPreviousData,
    refetchInterval: () => (socketUp ? false : BRAIN_POLL_MS),
    refetchOnWindowFocus: true,
  });
}

/** One node with its neighbours; `id` null keeps it idle. A 404 is not retried. */
export function useBrainNode(id, includeEpisodes = false, includeDocuments = false) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.brainNode(userId, id, includeEpisodes, includeDocuments),
    enabled: enabledBase && Boolean(id),
    queryFn: () => fetchBrainNode(id, includeEpisodes, includeDocuments),
    retry: (count, error) => !(error && error.status === 404) && count < 1,
  });
}

/** mutateAsync(id) forgets a node, then refreshes the map. */
export function useForgetBrainNode() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id) => deleteBrainNode(id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.brain(userId) }),
  });
}

/** The latest outside view of the signed-in user; `enabled` false keeps it idle (nothing is fetched). */
export function useOutsideView(enabled = true) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.outsideView(userId),
    enabled: enabledBase && enabled,
    queryFn: fetchOutsideView,
    staleTime: 60000,
  });
}

/** mutateAsync() queues a new run (the result arrives minutes later, when the page is opened again). */
export function useRunOutsideView() {
  return useMutation({ mutationFn: queueOutsideView });
}

/** The grounding record of the signed-in user; `enabled` false keeps it idle (nothing is fetched). */
export function useGrounding(enabled = true, days = 7) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.grounding(userId, days),
    enabled: enabledBase && enabled,
    queryFn: () => fetchGrounding(days),
    staleTime: 60000,
  });
}
