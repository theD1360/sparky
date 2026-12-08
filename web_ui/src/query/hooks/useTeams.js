import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  acceptInvite,
  addTeamMember,
  changeTeamMemberRole,
  createAdminInvite,
  createTeam,
  createTeamInvite,
  deleteTeam,
  fetchAdminInvites,
  fetchAdminSettings,
  fetchAdminTeams,
  fetchInvitePreview,
  fetchMyTeams,
  fetchRegistration,
  fetchTeam,
  fetchTeamInvites,
  fetchTeamMembers,
  fetchTeamRoles,
  removeTeamMember,
  revokeAdminInvite,
  revokeTeamInvite,
  updateAdminSettings,
  updateTeam,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const NONE = [];

/** Query for one signed-in user's resource; `enabled: false` waits (for example the caller lacks the permission). */
function useUserQuery(keyFor, queryFn, { enabled = true } = {}) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return useQuery({ queryKey: keyFor(userId), queryFn, enabled: Boolean(enabled && userId && token) });
}

/** The user's teams: `{ id, name, description, member_count, my_role: {id, name}, my_permissions }`. */
export function useMyTeams(options) {
  const query = useUserQuery((u) => qk.teams(u), fetchMyTeams, options);
  return { ...query, teams: (query.data && query.data.teams) || NONE };
}

/** Team-scope roles for pickers: `{ id, name, builtin, permissions }`. */
export function useTeamRoles(options = {}) {
  const { token } = useAuth();
  const query = useQuery({ queryKey: qk.teamRoles(), queryFn: fetchTeamRoles, enabled: Boolean((options.enabled ?? true) && token) });
  return { ...query, roles: (query.data && query.data.roles) || NONE };
}

/** One team with `my_role` and `my_permissions`. */
export const useTeam = (teamId, options = {}) =>
  useUserQuery((u) => qk.team(u, teamId), () => fetchTeam(teamId), { enabled: Boolean(teamId) && (options.enabled ?? true) });

export function useTeamMembers(teamId, options = {}) {
  const query = useUserQuery((u) => qk.teamMembers(u, teamId), () => fetchTeamMembers(teamId), {
    enabled: Boolean(teamId) && (options.enabled ?? true),
  });
  return { ...query, members: (query.data && query.data.members) || NONE };
}

/** Needs team.invites.manage in that team: pass `enabled` accordingly. */
export function useTeamInvites(teamId, options = {}) {
  const query = useUserQuery((u) => qk.teamInvites(u, teamId), () => fetchTeamInvites(teamId), {
    enabled: Boolean(teamId) && (options.enabled ?? true),
  });
  return { ...query, invites: (query.data && query.data.invites) || NONE };
}

/** A mutation that refetches the user's teams (every team entry lives under that prefix) and the admin team list. */
function useTeamsMutation(mutationFn) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  return useMutation({
    mutationFn,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
        queryClient.invalidateQueries({ queryKey: qk.admin.teams() }),
        queryClient.invalidateQueries({ queryKey: qk.admin.invites() }),
      ]),
  });
}

/** mutate({ name, description }) */
export const useCreateTeam = () => useTeamsMutation((body) => createTeam(body));
/** mutate({ id, body }) */
export const useUpdateTeam = () => useTeamsMutation(({ id, body }) => updateTeam(id, body));
/** mutate(id) */
export const useDeleteTeam = () => useTeamsMutation((id) => deleteTeam(id));
/** mutate({ teamId, user, roleId }) */
export const useAddTeamMember = () =>
  useTeamsMutation(({ teamId, user, roleId }) => addTeamMember(teamId, { user, role_id: roleId }));
/** mutate({ teamId, userId, roleId }) */
export const useChangeTeamMemberRole = () =>
  useTeamsMutation(({ teamId, userId, roleId }) => changeTeamMemberRole(teamId, userId, roleId));
/** mutate({ teamId, userId }): removes the member, or leaves the team when it is you. */
export const useRemoveTeamMember = () => useTeamsMutation(({ teamId, userId }) => removeTeamMember(teamId, userId));
/** mutate({ teamId, body }) resolves with the invite and its one-time `token` and `link`. */
export const useCreateTeamInvite = () => useTeamsMutation(({ teamId, body }) => createTeamInvite(teamId, body));
/** mutate({ teamId, inviteId }) */
export const useRevokeTeamInvite = () => useTeamsMutation(({ teamId, inviteId }) => revokeTeamInvite(teamId, inviteId));

// -- admin -------------------------------------------------------------------------------------

function useAdminQuery(queryKey, queryFn, { enabled = true } = {}) {
  const { token } = useAuth();
  return useQuery({ queryKey, queryFn, enabled: Boolean(enabled && token) });
}

/** Every team on the server (teams.manage). */
export function useAdminTeams(options) {
  const query = useAdminQuery(qk.admin.teams(), fetchAdminTeams, options);
  return { ...query, teams: (query.data && query.data.teams) || NONE };
}

/** Every site invitation (invites.manage). */
export function useAdminInvites(options) {
  const query = useAdminQuery(qk.admin.invites(), fetchAdminInvites, options);
  return { ...query, invites: (query.data && query.data.invites) || NONE };
}

export const useAdminSettings = (options) => useAdminQuery(qk.admin.settings(), fetchAdminSettings, options);

/** mutate({ registration_mode?, team_creation? }) */
export function useUpdateAdminSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body) => updateAdminSettings(body),
    onSuccess: (data) => queryClient.setQueryData(qk.admin.settings(), data),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.admin.settings() }),
  });
}

/** mutate(body) resolves with the invite and its one-time `token` and `link`. */
export function useCreateAdminInvite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body) => createAdminInvite(body),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.admin.invites() }),
  });
}

/** mutate(inviteId) */
export function useRevokeAdminInvite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id) => revokeAdminInvite(id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.admin.invites() }),
  });
}

// -- public ------------------------------------------------------------------------------------

/** The invitation behind a link; never refetched in the background (accepting changes its use count). */
export function useInvitePreview(token) {
  return useQuery({
    queryKey: qk.invitePreview(token),
    queryFn: () => fetchInvitePreview(token),
    enabled: Boolean(token),
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** mutate(token); refreshes the user's teams. */
export function useAcceptInvite() {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  return useMutation({
    mutationFn: (token) => acceptInvite(token),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.teams(userId) }),
  });
}

/** How sign-up works here: `{ mode: 'open' | 'invite', first_user }`. */
export const useRegistrationInfo = () =>
  useQuery({ queryKey: qk.registration(), queryFn: fetchRegistration, retry: false, refetchOnWindowFocus: false });
