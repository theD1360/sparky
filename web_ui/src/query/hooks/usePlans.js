import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchPlan, fetchChatPlans, fetchPlanVersions, approvePlan, abandonPlan, updatePlan } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/** One plan with its steps (the error carries `status`; a 404 means discarded, or not yours). */
export function usePlan(id) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.plan(userId, id),
    enabled: enabledBase && Boolean(id),
    queryFn: () => fetchPlan(id),
  });
}

/** The versions of a plan, newest first (any version id of the plan will do). */
export function usePlanVersions(id, enabled = true) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.planVersions(userId, id),
    enabled: enabledBase && Boolean(id) && enabled,
    queryFn: () => fetchPlanVersions(id),
  });
}

/**
 * The plan the open chat is running, or null. `signature` changes whenever the chat's progress list does,
 * so the plan is read again as steps are ticked off.
 */
export function useChatPlan(chatId, signature) {
  const { userId, enabledBase } = useUserId();
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: qk.chatPlan(userId, chatId, signature),
    enabled: enabledBase && Boolean(chatId),
    queryFn: async () => {
      const plans = await fetchChatPlans(chatId);
      // Progress moved: the plan cards and the viewer read the plan by id, so refresh those too.
      queryClient.invalidateQueries({ queryKey: [...qk.plans(userId), 'item'] });
      return Array.isArray(plans) && plans.length ? plans[0] : null;
    },
    retry: false,
    staleTime: 0,
    placeholderData: (previous) => previous,
  });
  return query.data || null;
}

// A plan is also a row of the document list, so its status changes refresh both.
const useInvalidatePlans = () => {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: qk.plans(userId) }),
      queryClient.invalidateQueries({ queryKey: qk.documents(userId) }),
    ]);
};

/** mutateAsync({ id }) resolves with the approved plan. */
export function useApprovePlan() {
  const invalidate = useInvalidatePlans();
  return useMutation({ mutationFn: ({ id }) => approvePlan(id), onSettled: invalidate });
}

/** mutateAsync({ id }) resolves with the abandoned plan. */
export function useAbandonPlan() {
  const invalidate = useInvalidatePlans();
  return useMutation({ mutationFn: ({ id }) => abandonPlan(id), onSettled: invalidate });
}

/** mutateAsync({ id, body }) resolves with the new version of the plan (a new id; the old one is now history). */
export function useUpdatePlan() {
  const invalidate = useInvalidatePlans();
  return useMutation({ mutationFn: ({ id, body }) => updatePlan(id, body), onSettled: invalidate });
}
