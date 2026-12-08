import React, { useState } from 'react';
import { Box, Button } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { announce } from '../chat/announce';
import { useAuth } from '../auth/AuthProvider';
import { useAdminRoles } from '../../query/hooks/useAdminRoles';
import { useAdminInvites, useAdminTeams, useCreateAdminInvite, useRevokeAdminInvite, useTeamRoles } from '../../query/hooks/useTeams';
import { hasPermission } from '../../utils/permissions';
import CreateInviteDialog from '../teams/CreateInviteDialog';
import { InvitesTable } from '../teams/inviteUi';
import { ActionMessage, LoadError, Loading, PaneHeader, errorText } from './adminUi';

/** Admin → Invites: server invitations (needs invites.manage). The link of a new one is shown once. */
export default function InvitesPane() {
  const { user } = useAuth();
  const query = useAdminInvites();
  const canSeeTeams = hasPermission(user, 'teams.manage');
  const teams = useAdminTeams({ enabled: canSeeTeams });
  const teamRoles = useTeamRoles();
  const canListRoles = hasPermission(user, 'roles.manage') || hasPermission(user, 'users.view');
  const siteRoles = useAdminRoles({ enabled: canListRoles });
  const create = useCreateAdminInvite();
  const revoke = useRevokeAdminInvite();
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState(null);

  const siteRoleNames = canListRoles ? siteRoles.items.filter((r) => r.scope === 'site').map((r) => r.name) : ['user'];

  const handleRevoke = async (invite) => {
    setMessage(null);
    try {
      await revoke.mutateAsync(invite.id);
      announce('Invitation revoked');
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to revoke invitation') });
    }
  };

  return (
    <Box>
      <PaneHeader
        title="Invites"
        description="Invitation links for people to join the server, and optionally a team. A link works until it expires, is revoked or reaches its use limit."
        actions={
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setOpen(true)}>
            Create invitation
          </Button>
        }
      />
      <ActionMessage message={message} onClose={() => setMessage(null)} />
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load invitations" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading invitations" />
      ) : (
        <InvitesTable invites={query.invites} showTeam onRevoke={handleRevoke} />
      )}
      <CreateInviteDialog
        open={open}
        mode="site"
        teams={canSeeTeams ? teams.teams : []}
        teamRoles={teamRoles.roles}
        siteRoles={siteRoleNames.length ? siteRoleNames : ['user']}
        busy={create.isPending}
        create={(body) => create.mutateAsync(body)}
        onClose={() => setOpen(false)}
      />
    </Box>
  );
}
