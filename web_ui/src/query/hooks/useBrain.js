import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchBrainGraph, fetchBrainNode, deleteBrainNode } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';
import { GRAPH_LIMIT } from '../../utils/brain';

/** Safety-net refresh of the map while the tab is visible. */
export const BRAIN_POLL_MS = 60000;

const GRAPH_PARAMS = { namespaces: 'domain,persona,self', limit: GRAPH_LIMIT };

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/** The whole map. Refreshed by `knowledge` resource events. */
export function useBrainGraph() {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.brainGraph(userId, GRAPH_PARAMS),
    enabled: enabledBase,
    queryFn: () => fetchBrainGraph(GRAPH_PARAMS),
    staleTime: 30000,
    // Not every knowledge change emits a resource event to every viewer, so poll gently (only while the
    // tab is visible: refetchIntervalInBackground is false) and refetch when the window regains focus.
    refetchInterval: BRAIN_POLL_MS,
    refetchOnWindowFocus: true,
  });
}

/** One node with its neighbours; `id` null keeps it idle. A 404 is not retried. */
export function useBrainNode(id) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.brainNode(userId, id),
    enabled: enabledBase && Boolean(id),
    queryFn: () => fetchBrainNode(id),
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
