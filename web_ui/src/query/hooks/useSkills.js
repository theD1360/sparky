import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchSkills,
  fetchSkill,
  previewSkill,
  saveSkill,
  updateSkill,
  patchSkill,
  deleteSkill,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/**
 * The signed-in user's skills (a bare array: built-in, server and their own). `enabled` lets a screen
 * load the list only while it is visible.
 */
export function useSkills({ enabled = true } = {}) {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.skills(userId),
    enabled: enabledBase && enabled,
    queryFn: fetchSkills,
  });
  return { ...query, skills: Array.isArray(query.data) ? query.data : EMPTY };
}

/** One skill's SKILL.md and file list, loaded when `enabled` (a row is expanded). */
export function useSkill(source, name, { enabled = true, teamId = null } = {}) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: teamId ? [...qk.skill(userId, source, name), teamId] : qk.skill(userId, source, name),
    enabled: enabledBase && enabled && Boolean(source && name),
    queryFn: () => (teamId ? fetchSkill(source, name, teamId) : fetchSkill(source, name)),
  });
}

/** Every mutation refetches the list (and any open skill text) when it settles. */
function useSkillMutation(mutationFn, options = {}) {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  const key = qk.skills(userId);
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

/** mutateAsync({ source, name, enabled }): the switch moves at once; a failure puts it back. */
export function useSetSkillEnabled() {
  return useSkillMutation(({ source, name, enabled }) => patchSkill(source, name, { enabled }), {
    optimistic: (data, { source, name, enabled }) =>
      data.map((s) => (s.source === source && s.name === name ? { ...s, enabled } : s)),
  });
}

/** mutateAsync({ name, allow }): "allow in scheduled tasks" for one of your own skills. */
export function useSetSkillUnattended() {
  return useSkillMutation(({ name, allow }) => patchSkill('user', name, { allow_unattended: allow }), {
    optimistic: (data, { name, allow }) =>
      data.map((s) => (s.source === 'user' && s.name === name ? { ...s, allow_unattended: allow } : s)),
  });
}

/** mutateAsync(input): input is { file }, { url, path? } or { name, description, body }; resolves with the preview. Saves nothing. */
export function usePreviewSkill() {
  return useMutation({ mutationFn: (input) => previewSkill(input) });
}

/** mutateAsync(input): saves a reviewed skill, disabled. */
export function useSaveSkill() {
  return useSkillMutation((input) => saveSkill(input));
}

/** mutateAsync({ name, body }): body is { skill_md } or { description, body } (and optional files). */
export function useUpdateSkill() {
  return useSkillMutation(({ name, body }) => updateSkill(name, body));
}

/** mutateAsync({ name }) */
export function useDeleteSkill() {
  return useSkillMutation(({ name }) => deleteSkill(name), {
    optimistic: (data, { name }) => data.filter((s) => !(s.source === 'user' && s.name === name)),
  });
}
