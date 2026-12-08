import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchAdminSkills,
  fetchAdminSkill,
  previewAdminSkill,
  saveAdminSkill,
  updateAdminSkill,
  setAdminSkillEnabled,
  deleteAdminSkill,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

/** Every built-in and server skill, `enabled` being the setting for everyone. `enabled: false` waits (a tab not open yet). */
export function useAdminSkills({ enabled = true } = {}) {
  const { token } = useAuth();
  const query = useQuery({ queryKey: qk.admin.skills(), queryFn: fetchAdminSkills, enabled: Boolean(enabled && token) });
  return { ...query, skills: Array.isArray(query.data) ? query.data : EMPTY };
}

/** One skill's SKILL.md and file list (on or off), loaded when `enabled`. */
export function useAdminSkill(source, name, { enabled = true } = {}) {
  const { token } = useAuth();
  return useQuery({
    queryKey: qk.admin.skill(source, name),
    queryFn: () => fetchAdminSkill(source, name),
    enabled: Boolean(enabled && token && source && name),
  });
}

function useAdminSkillMutation(mutationFn, options = {}) {
  const queryClient = useQueryClient();
  const key = qk.admin.skills();
  return useMutation({
    mutationFn,
    ...(options.optimistic
      ? {
          onMutate: async (variables) => {
            await queryClient.cancelQueries({ queryKey: key });
            const previous = queryClient.getQueryData(key);
            queryClient.setQueryData(key, (data) => (Array.isArray(data) ? options.optimistic(data, variables) : data));
            return { previous };
          },
          onError: (error, variables, context) => {
            if (context && context.previous !== undefined) queryClient.setQueryData(key, context.previous);
          },
        }
      : {}),
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/** mutateAsync({ source, name, enabled }): on or off for everyone; the switch moves at once. */
export const useSetAdminSkillEnabled = () =>
  useAdminSkillMutation(({ source, name, enabled }) => setAdminSkillEnabled(source, name, enabled), {
    optimistic: (data, { source, name, enabled }) =>
      data.map((s) => (s.source === source && s.name === name ? { ...s, enabled } : s)),
  });

/** mutateAsync(input): a preview of a server skill; saves nothing. */
export const usePreviewAdminSkill = () => useMutation({ mutationFn: (input) => previewAdminSkill(input) });

/** mutateAsync(input): saves a reviewed server skill. */
export const useSaveAdminSkill = () => useAdminSkillMutation((input) => saveAdminSkill(input));

/** mutateAsync({ name, body }) */
export const useUpdateAdminSkill = () => useAdminSkillMutation(({ name, body }) => updateAdminSkill(name, body));

/** mutateAsync({ name }) */
export const useDeleteAdminSkill = () =>
  useAdminSkillMutation(({ name }) => deleteAdminSkill(name), {
    optimistic: (data, { name }) => data.filter((s) => !(s.source === 'server' && s.name === name)),
  });
