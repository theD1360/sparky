import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, Tab, Tabs, TextField, Typography } from '@mui/material';
import { Add as AddIcon, ArrowBack as ArrowBackIcon, Delete as DeleteIcon, ExitToApp as LeaveIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAuth } from '../auth/AuthProvider';
import {
  useAddTeamMember,
  useChangeTeamMemberRole,
  useCreateTeamInvite,
  useDeleteTeam,
  useRemoveTeamMember,
  useRevokeTeamInvite,
  useTeam,
  useTeamInvites,
  useTeamMembers,
  useTeamRoles,
  useUpdateTeam,
} from '../../query/hooks/useTeams';
import { ActionMessage, LoadError, Loading, PersonCell, Pill, SectionCard, errorText } from '../admin/adminUi';
import CreateInviteDialog from './CreateInviteDialog';
import { InvitesTable } from './inviteUi';
import { TeamDocumentsTab, TeamKnowledgeTab, TeamMcpTab, TeamSkillsTab } from './TeamSharingTabs';
import TeamActivityTab from './TeamActivityTab';
import { useTeamSharing } from '../../query/hooks/useTeamSharing';

/** A team role is within reach when every permission it grants is one the viewer holds in this team. */
export const withinReach = (role, myPermissions) =>
  Boolean(role) && (role.permissions || []).every((p) => myPermissions.includes(p));

/**
 * One team: settings, members and invitations, each gated by the viewer's team permissions
 * (`my_permissions` from the server; the server enforces them again). `onBack` returns to the list;
 * `onGone` runs after the viewer leaves or deletes the team.
 */
export default function TeamDetail({ teamId, onBack, onGone, onOpenDocuments }) {
  const { user } = useAuth();
  const teamQuery = useTeam(teamId);
  const team = teamQuery.data;
  const perms = (team && team.my_permissions) || [];
  const can = (p) => perms.includes(p);
  const membersQuery = useTeamMembers(teamId);
  const invitesQuery = useTeamInvites(teamId, { enabled: can('team.invites.manage') });
  const { roles } = useTeamRoles();
  const rolesById = useMemo(() => Object.fromEntries(roles.map((r) => [r.id, r])), [roles]);

  const update = useUpdateTeam();
  const addMember = useAddTeamMember();
  const changeRole = useChangeTeamMemberRole();
  const removeMember = useRemoveTeamMember();
  const createInvite = useCreateTeamInvite();
  const revokeInvite = useRevokeTeamInvite();
  const deleteTeam = useDeleteTeam();

  const [form, setForm] = useState({ name: '', description: '' });
  const [newMember, setNewMember] = useState({ user: '', roleId: '' });
  const [message, setMessage] = useState(null);
  const [confirm, setConfirm] = useState(null); // { kind: 'remove' | 'leave' | 'delete', member? }
  const [inviting, setInviting] = useState(false);
  const [tab, setTab] = useState('overview'); // overview | documents | knowledge | skills | mcp | activity
  // What deleting the team removes (loaded only while the delete confirmation is open).
  const sharing = useTeamSharing(teamId, { enabled: Boolean(confirm && confirm.kind === 'delete') });

  useEffect(() => {
    if (team) setForm({ name: team.name, description: team.description || '' });
  }, [team]);
  useEffect(() => {
    if (roles.length && !newMember.roleId) {
      const member = roles.find((r) => r.name === 'member') || roles[0];
      setNewMember((m) => ({ ...m, roleId: member.id }));
    }
  }, [roles, newMember.roleId]);

  const run = async (action, okText, fallback) => {
    setMessage(null);
    try {
      const result = await action();
      if (okText) announce(okText);
      return result === undefined ? true : result;
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, fallback) });
      return false;
    }
  };

  if (teamQuery.isError && !team) {
    return <LoadError error={teamQuery.error} fallback="Failed to load the team" onRetry={() => teamQuery.refetch()} />;
  }
  if (!team) return <Loading label="Loading team" />;

  const members = membersQuery.members;
  const ownerCount = members.filter((m) => rolesById[m.role_id] && rolesById[m.role_id].name === 'owner' && rolesById[m.role_id].builtin).length;
  const isMember = Boolean(team.my_role);

  const handleSave = () =>
    run(() => update.mutateAsync({ id: teamId, body: { name: form.name, description: form.description } }), 'Team saved', 'Failed to save team');

  const handleAdd = async () => {
    if (!newMember.user.trim()) return;
    const ok = await run(
      () => addMember.mutateAsync({ teamId, user: newMember.user.trim(), roleId: newMember.roleId }),
      'Member added',
      'Failed to add member'
    );
    if (ok) setNewMember((m) => ({ ...m, user: '' }));
  };

  const handleConfirm = async () => {
    const { kind, member } = confirm;
    let ok;
    if (kind === 'delete') {
      ok = await run(() => deleteTeam.mutateAsync(teamId), `${team.name} deleted`, 'Failed to delete team');
    } else {
      const userId = kind === 'leave' ? user.id : member.user_id;
      ok = await run(
        () => removeMember.mutateAsync({ teamId, userId }),
        kind === 'leave' ? `Left ${team.name}` : `${member.username} removed`,
        kind === 'leave' ? 'Failed to leave team' : 'Failed to remove member'
      );
    }
    setConfirm(null);
    if (ok && (kind === 'delete' || kind === 'leave') && onGone) onGone();
  };

  const confirmBusy = removeMember.isPending || deleteTeam.isPending;
  const copy = {
    delete: {
      title: `Delete ${team.name}?`,
      message: `The team, its members and its invitations are removed${
        sharing.data
          ? `, along with its ${sharing.data.collections} ${sharing.data.collections === 1 ? 'collection' : 'collections'} and ${sharing.data.documents} ${sharing.data.documents === 1 ? 'document' : 'documents'} (and their original files), ${sharing.data.skills} ${sharing.data.skills === 1 ? 'skill' : 'skills'} and ${sharing.data.mcp_servers} MCP ${sharing.data.mcp_servers === 1 ? 'server' : 'servers'}`
          : ' with everything it shares'
      }. This can't be undone.`,
      label: 'Delete',
    },
    leave: { title: `Leave ${team.name}?`, message: 'You lose access to the team until someone adds you again.', label: 'Leave' },
    remove: { title: confirm && confirm.member ? `Remove ${confirm.member.username}?` : '', message: 'They lose access to the team.', label: 'Remove' },
  }[confirm ? confirm.kind : 'remove'];

  return (
    <Box>
      {onBack ? (
        <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mb: 1 }}>
          All teams
        </Button>
      ) : null}
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1.5, flexWrap: 'wrap' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, minWidth: 0 }}>
          <Box
            aria-hidden="true"
            sx={{
              width: 56,
              height: 56,
              borderRadius: '14px',
              flex: 'none',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 24,
              fontWeight: 600,
              color: 'primary.main',
              bgcolor: 'surface.selected',
            }}
          >
            {(team.name.trim()[0] || '?').toUpperCase()}
          </Box>
          <Box sx={{ minWidth: 0 }}>
            <Typography component="h2" sx={{ fontSize: 24, fontWeight: 600, letterSpacing: '-0.01em' }}>
              {team.name}
            </Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mt: 0.5 }}>
              {isMember ? <Pill tone="accent">Your role: {team.my_role.name}</Pill> : <Typography sx={{ fontSize: 14, color: 'text.muted' }}>You are not a member of this team.</Typography>}
              {membersQuery.data !== undefined ? (
                <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
                  {members.length} {members.length === 1 ? 'member' : 'members'}
                </Typography>
              ) : null}
            </Box>
          </Box>
        </Box>
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
          {isMember ? (
            <Button variant="outlined" startIcon={<LeaveIcon />} onClick={() => setConfirm({ kind: 'leave' })}>
              Leave team
            </Button>
          ) : null}
        </Box>
      </Box>
      <Box sx={{ mt: 2 }}>
        <ActionMessage message={message} onClose={() => setMessage(null)} />
      </Box>

      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Team sections" sx={{ mt: 2, borderBottom: 1, borderColor: 'border.default' }}>
        <Tab value="overview" label="Overview" id="team-tab-overview" aria-controls="team-panel" />
        <Tab value="documents" label="Documents" id="team-tab-documents" aria-controls="team-panel" />
        {isMember ? <Tab value="knowledge" label="Knowledge" id="team-tab-knowledge" aria-controls="team-panel" /> : null}
        <Tab value="skills" label="Skills" id="team-tab-skills" aria-controls="team-panel" />
        <Tab value="mcp" label="MCP servers" id="team-tab-mcp" aria-controls="team-panel" />
        {can('team.settings.manage') ? <Tab value="activity" label="Activity" id="team-tab-activity" aria-controls="team-panel" /> : null}
      </Tabs>
      <Box role="tabpanel" id="team-panel" aria-labelledby={`team-tab-${tab}`}>
        {tab === 'documents' ? (
          <TeamDocumentsTab teamId={teamId} teamName={team.name} canWrite={can('team.documents.write')} onOpenDocuments={onOpenDocuments} />
        ) : null}
        {/* canWrite comes from the notes response itself: only the member's own role counts here, not a site-wide permission */}
        {tab === 'knowledge' && isMember ? <TeamKnowledgeTab teamId={teamId} teamName={team.name} /> : null}
        {tab === 'skills' ? <TeamSkillsTab teamId={teamId} teamName={team.name} canManage={can('team.skills.manage')} /> : null}
        {tab === 'mcp' ? <TeamMcpTab teamId={teamId} teamName={team.name} canManage={can('team.mcp.manage')} /> : null}
        {tab === 'activity' && can('team.settings.manage') ? <TeamActivityTab teamId={teamId} teamName={team.name} /> : null}
        {tab === 'overview' ? (
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(0, 1fr) 340px' }, gap: 2, mt: 2.5, alignItems: 'start' }}>
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
              <SectionCard title="Members" description="People in this team and what they can do.">
                <Box component="section" aria-label="Members">
                  {can('team.members.manage') ? (
                    <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', px: 2.5, pb: 2, alignItems: 'flex-start' }}>
                      <TextField
                        size="small"
                        label="Username or email"
                        value={newMember.user}
                        onChange={(e) => setNewMember({ ...newMember, user: e.target.value })}
                        sx={{ minWidth: 220, flex: '1 1 220px' }}
                      />
                      <TextField
                        select
                        size="small"
                        label="Role"
                        value={newMember.roleId}
                        onChange={(e) => setNewMember({ ...newMember, roleId: e.target.value })}
                        slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}
                      >
                        {roles.map((r) => (
                          <option key={r.id} value={r.id} disabled={!withinReach(r, perms)}>
                            {r.name}
                          </option>
                        ))}
                      </TextField>
                      <Button variant="contained" startIcon={<AddIcon />} onClick={handleAdd} disabled={addMember.isPending || !newMember.user.trim()}>
                        Add member
                      </Button>
                    </Box>
                  ) : null}
                  {membersQuery.isError && membersQuery.data === undefined ? (
                    <Box sx={{ px: 2.5, pb: 2 }}>
                      <LoadError error={membersQuery.error} fallback="Failed to load members" onRetry={() => membersQuery.refetch()} />
                    </Box>
                  ) : membersQuery.isLoading ? (
                    <Loading label="Loading members" />
                  ) : members.length === 0 ? (
                    <Typography sx={{ fontSize: 14, color: 'text.muted', px: 2.5, pb: 2.5 }}>No members.</Typography>
                  ) : (
                    <Box role="list" aria-label="Team members">
                      {members.map((m) => {
                        const current = rolesById[m.role_id];
                        const manageable = can('team.members.manage') && withinReach(current, perms);
                        const self = m.user_id === user.id;
                        return (
                          <Box
                            key={m.user_id}
                            role="listitem"
                            sx={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: 1.5,
                              flexWrap: 'wrap',
                              px: 2.5,
                              py: 1.25,
                              borderTop: 1,
                              borderColor: 'border.default',
                              '&:hover': { bgcolor: 'surface.hover' },
                            }}
                          >
                            <Box sx={{ flex: '1 1 200px', minWidth: 0 }}>
                              <PersonCell name={m.username} detail={m.email} suffix={self ? 'you' : null} />
                            </Box>
                            {can('team.members.manage') ? (
                              <TextField
                                select
                                size="small"
                                value={m.role_id}
                                disabled={!manageable || changeRole.isPending}
                                onChange={(e) =>
                                  run(
                                    () => changeRole.mutateAsync({ teamId, userId: m.user_id, roleId: e.target.value }),
                                    `${m.username} is now ${(rolesById[e.target.value] || {}).name || 'updated'}`,
                                    'Failed to change role'
                                  )
                                }
                                slotProps={{ select: { native: true }, htmlInput: { 'aria-label': `Role of ${m.username}` } }}
                              >
                                {roles.map((r) => (
                                  <option key={r.id} value={r.id} disabled={!withinReach(r, perms) && r.id !== m.role_id}>
                                    {r.name}
                                  </option>
                                ))}
                              </TextField>
                            ) : (
                              <Pill>{m.role_name}</Pill>
                            )}
                            {!self && manageable ? (
                              <Button size="small" color="error" onClick={() => setConfirm({ kind: 'remove', member: m })} aria-label={`Remove ${m.username}`}>
                                Remove
                              </Button>
                            ) : null}
                          </Box>
                        );
                      })}
                    </Box>
                  )}
                </Box>
              </SectionCard>

              {can('team.invites.manage') ? (
                <SectionCard
                  title="Invitations"
                  description="Links that let people join this team."
                  actions={
                    invitesQuery.invites.length > 0 ? (
                      <Button variant="contained" startIcon={<AddIcon />} onClick={() => setInviting(true)} disabled={roles.length === 0}>
                        Create invitation
                      </Button>
                    ) : null
                  }
                >
                  <Box component="section" aria-label="Invitations">
                    {invitesQuery.isError && invitesQuery.data === undefined ? (
                      <Box sx={{ px: 2.5, pb: 2 }}>
                        <LoadError error={invitesQuery.error} fallback="Failed to load invitations" onRetry={() => invitesQuery.refetch()} />
                      </Box>
                    ) : invitesQuery.isLoading ? (
                      <Loading label="Loading invitations" />
                    ) : (
                      <InvitesTable
                        bare
                        invites={invitesQuery.invites}
                        emptyAction={
                          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setInviting(true)} disabled={roles.length === 0}>
                            Create invitation
                          </Button>
                        }
                        onRevoke={(invite) =>
                          run(() => revokeInvite.mutateAsync({ teamId, inviteId: invite.id }), 'Invitation revoked', 'Failed to revoke invitation')
                        }
                      />
                    )}
                    <CreateInviteDialog
                      open={inviting}
                      mode="team"
                      teamRoles={roles.filter((r) => withinReach(r, perms))}
                      busy={createInvite.isPending}
                      create={(body) => createInvite.mutateAsync({ teamId, body })}
                      onClose={() => setInviting(false)}
                    />
                  </Box>
                </SectionCard>
              ) : null}
            </Box>

            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
              {isMember && ownerCount === 1 && team.my_role.name === 'owner' ? (
                <Alert severity="warning">You are the only owner. Make another member an owner before you leave or step down.</Alert>
              ) : null}
              {can('team.settings.manage') ? (
                <SectionCard title="Team details">
                  <Box component="section" aria-label="Team settings" sx={{ display: 'flex', flexDirection: 'column', gap: 2, px: 2.5, pb: 2.5 }}>
                    <TextField label="Team name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                    <TextField label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} multiline />
                    <Box>
                      <Button variant="contained" onClick={handleSave} disabled={update.isPending || !form.name.trim()}>
                        Save team
                      </Button>
                    </Box>
                  </Box>
                </SectionCard>
              ) : team.description ? (
                <SectionCard title="About">
                  <Typography sx={{ fontSize: 14, px: 2.5, pb: 2.5 }}>{team.description}</Typography>
                </SectionCard>
              ) : null}
              {can('team.delete') ? (
                <SectionCard title="Danger zone" description="Deleting a team removes its members, invitations and everything it shares.">
                  <Box sx={{ px: 2.5, pb: 2.5 }}>
                    <Button variant="outlined" color="error" startIcon={<DeleteIcon />} onClick={() => setConfirm({ kind: 'delete' })}>
                      Delete team
                    </Button>
                  </Box>
                </SectionCard>
              ) : null}
            </Box>
          </Box>
        ) : null}
      </Box>

      <ConfirmDialog
        open={Boolean(confirm)}
        title={copy.title}
        message={copy.message}
        confirmLabel={copy.label}
        destructive
        busy={confirmBusy}
        onConfirm={handleConfirm}
        onClose={() => setConfirm(null)}
      />
    </Box>
  );
}
