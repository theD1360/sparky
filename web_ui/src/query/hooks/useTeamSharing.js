import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  createDocumentCollection,
  deleteDocumentCollection,
  createTeamMcpServer,
  createTeamNote,
  deleteTeamNote,
  fetchTeamKnowledge,
  updateTeamNote,
  deleteTeamMcpServer,
  deleteTeamSkill,
  fetchTeamCollections,
  fetchTeamMcpServers,
  fetchTeamSharing,
  fetchTeamSkill,
  fetchTeamSkills,
  patchTeamSkill,
  previewTeamSkill,
  saveTeamSkill,
  updateTeamMcpServer,
  updateTeamSkill,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

function useShared(teamId, kind, queryFn, { enabled = true, name } = {}) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.teamShared(userId, teamId, kind, name),
    queryFn,
    enabled: Boolean(enabledBase && teamId && enabled),
  });
}

/** `{ collections, documents, skills, mcp_servers }`: what the team shares (what deleting it removes). */
export const useTeamSharing = (teamId, options) => useShared(teamId, 'sharing', () => fetchTeamSharing(teamId), options);

/** The team's document collections. */
export function useTeamCollections(teamId, options) {
  const query = useShared(teamId, 'collections', () => fetchTeamCollections(teamId), options);
  return { ...query, collections: Array.isArray(query.data) ? query.data : EMPTY };
}

export function useTeamSkills(teamId, options) {
  const query = useShared(teamId, 'skills', () => fetchTeamSkills(teamId), options);
  return { ...query, skills: Array.isArray(query.data) ? query.data : EMPTY };
}

/** One team skill's text and files, loaded when `enabled` (a row is expanded). */
export const useTeamSkill = (teamId, name, options = {}) =>
  useShared(teamId, 'skill', () => fetchTeamSkill(teamId, name), { ...options, name, enabled: Boolean(name) && (options.enabled ?? true) });

/** `{ servers: [...] }` with every secret masked by the server. */
export function useTeamMcpServers(teamId, options) {
  const query = useShared(teamId, 'mcp', () => fetchTeamMcpServers(teamId), options);
  return { ...query, servers: (query.data && query.data.servers) || EMPTY };
}

/** `{ notes, canWrite }`: the team's notes (search with `q`). Members only: anyone else gets an error. */
export function useTeamKnowledge(teamId, q = '', options) {
  const query = useShared(teamId, `knowledge:${q}`, () => fetchTeamKnowledge(teamId, q), options);
  return {
    ...query,
    notes: (query.data && Array.isArray(query.data.notes) && query.data.notes) || EMPTY,
    canWrite: Boolean(query.data && query.data.can_write),
  };
}

/** Every change refetches what the team shares, the user's own skills / tools / documents (a team's content reaches them too). */
function useSharedMutation(mutationFn) {
  const queryClient = useQueryClient();
  const { userId } = useUserId();
  return useMutation({
    mutationFn,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.skills(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.userMcpServers(userId) }),
      ]),
  });
}

export const usePreviewTeamSkill = () => useMutation({ mutationFn: ({ teamId, input }) => previewTeamSkill(teamId, input) });
export const useSaveTeamSkill = () => useSharedMutation(({ teamId, input }) => saveTeamSkill(teamId, input));
export const useUpdateTeamSkill = () => useSharedMutation(({ teamId, name, body }) => updateTeamSkill(teamId, name, body));
/** mutateAsync({ teamId, name, flags }): flags { enabled?, allow_unattended? }. */
export const usePatchTeamSkill = () => useSharedMutation(({ teamId, name, flags }) => patchTeamSkill(teamId, name, flags));
export const useDeleteTeamSkill = () => useSharedMutation(({ teamId, name }) => deleteTeamSkill(teamId, name));

export const useCreateTeamMcpServer = () => useSharedMutation(({ teamId, body }) => createTeamMcpServer(teamId, body));
export const useUpdateTeamMcpServer = () => useSharedMutation(({ teamId, name, body }) => updateTeamMcpServer(teamId, name, body));
export const useDeleteTeamMcpServer = () => useSharedMutation(({ teamId, name }) => deleteTeamMcpServer(teamId, name));

/** mutateAsync({ teamId, name }): a new collection of the team (needs team.documents.write there). */
export const useCreateTeamCollection = () => {
  const queryClient = useQueryClient();
  const { userId } = useUserId();
  return useMutation({
    mutationFn: ({ teamId, name }) => createDocumentCollection(name, teamId),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.documents(userId) }),
      ]),
  });
};

/** mutateAsync({ id }): deletes the collection AND the team documents in it. */
export const useDeleteTeamCollection = () => {
  const queryClient = useQueryClient();
  const { userId } = useUserId();
  return useMutation({
    mutationFn: ({ id }) => deleteDocumentCollection(id),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.documents(userId) }),
      ]),
  });
};

/** Notes change what members see on the brain map too, so it is refetched with the team's data. */
function useNoteMutation(mutationFn) {
  const queryClient = useQueryClient();
  const { userId } = useUserId();
  return useMutation({
    mutationFn,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.brain(userId) }),
      ]),
  });
}

/** mutateAsync({ teamId, body: { title, text, sources? } }) */
export const useCreateTeamNote = () => useNoteMutation(({ teamId, body }) => createTeamNote(teamId, body));
export const useUpdateTeamNote = () => useNoteMutation(({ teamId, noteId, body }) => updateTeamNote(teamId, noteId, body));
export const useDeleteTeamNote = () => useNoteMutation(({ teamId, noteId }) => deleteTeamNote(teamId, noteId));
