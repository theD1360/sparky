import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import TeamsPane from './TeamsPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', username: 'me', roles: ['user'], permissions: [] }, token: 't' }),
}));

const ALL = ['team.members.manage', 'team.invites.manage', 'team.documents.write', 'team.skills.manage', 'team.mcp.manage', 'team.knowledge.write', 'team.settings.manage', 'team.delete'];
const ROLES = [
  { id: 'r-owner', name: 'owner', builtin: true, permissions: ALL },
  { id: 'r-admin', name: 'admin', builtin: true, permissions: ALL.filter((p) => p !== 'team.delete') },
  { id: 'r-member', name: 'member', builtin: true, permissions: ['team.documents.write'] },
];
const members = [
  { user_id: 'me', username: 'me', role_id: 'r-admin', role_name: 'admin', email: 'me@x.io' },
  { user_id: 'o', username: 'olive', role_id: 'r-owner', role_name: 'owner', email: 'o@x.io' },
  { user_id: 'm', username: 'mel', role_id: 'r-member', role_name: 'member', email: 'm@x.io' },
];

const setupTeam = (myRole, perms, over = {}) => {
  const team = { id: 't1', name: 'Alpha', slug: 'alpha', description: '', member_count: 3, my_role: myRole, my_permissions: perms, ...over };
  api.fetchMyTeams.mockResolvedValue({ teams: [team] });
  api.fetchTeam.mockResolvedValue(team);
  api.fetchTeamMembers.mockResolvedValue({ members });
  api.fetchTeamInvites.mockResolvedValue({ invites: [] });
};

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <TeamsPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

const open = async () => {
  renderPane();
  await userEvent.click(await screen.findByText('Alpha'));
  await screen.findByRole('table', { name: 'Team members' });
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchTeamRoles.mockResolvedValue({ roles: ROLES });
});

test('lists my teams and says when there are none', async () => {
  api.fetchMyTeams.mockResolvedValue({ teams: [] });
  renderPane();
  expect(await screen.findByText('You are not in a team yet.')).toBeInTheDocument();
});

test('creates a team and opens it', async () => {
  api.fetchMyTeams.mockResolvedValue({ teams: [] });
  api.createTeam.mockResolvedValue({ id: 't1', name: 'Alpha' });
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.fetchMyTeams.mockResolvedValueOnce({ teams: [] });
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'Create team' }));
  await userEvent.type(screen.getByLabelText('Team name'), 'Alpha');
  await userEvent.click(screen.getByRole('button', { name: 'Create' }));
  await waitFor(() => expect(api.createTeam).toHaveBeenCalledWith({ name: 'Alpha' }));
  expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();
});

test('a plain member sees members read-only and no management controls', async () => {
  setupTeam({ id: 'r-member', name: 'member' }, ['team.documents.write']);
  await open();
  expect(screen.queryByRole('combobox', { name: /Role of/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add member' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Invitations' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Delete team' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Leave team' })).toBeInTheDocument();
});

test('a team admin changes a member role, but cannot touch an owner or give owner', async () => {
  setupTeam({ id: 'r-admin', name: 'admin' }, ALL.filter((p) => p !== 'team.delete'));
  api.changeTeamMemberRole.mockResolvedValue({});
  await open();
  expect(screen.getByRole('combobox', { name: 'Role of olive' })).toBeDisabled();
  const select = screen.getByRole('combobox', { name: 'Role of mel' });
  expect(select).toBeEnabled();
  expect(within(select).getByRole('option', { name: 'owner' })).toBeDisabled();
  await userEvent.selectOptions(select, 'r-admin');
  await waitFor(() => expect(api.changeTeamMemberRole).toHaveBeenCalledWith('t1', 'm', 'r-admin'));
  expect(screen.queryByRole('button', { name: 'Delete team' })).not.toBeInTheDocument();
});

test('removing a member asks first and shows a refusal', async () => {
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.removeTeamMember.mockRejectedValue(new Error('A team needs at least one owner.'));
  await open();
  expect(screen.queryByRole('button', { name: 'Remove me' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Remove mel' }));
  expect(api.removeTeamMember).not.toHaveBeenCalled();
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove' }));
  await waitFor(() => expect(api.removeTeamMember).toHaveBeenCalledWith('t1', 'm'));
  expect(await screen.findByText('A team needs at least one owner.')).toBeInTheDocument();
});

test('adds a member by username with a role', async () => {
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.addTeamMember.mockResolvedValue({});
  await open();
  await userEvent.type(screen.getByLabelText('Username or email'), 'zed');
  await userEvent.click(screen.getByRole('button', { name: 'Add member' }));
  await waitFor(() => expect(api.addTeamMember).toHaveBeenCalledWith('t1', { user: 'zed', role_id: 'r-member' }));
});

test('leaving as the last owner shows the server message', async () => {
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.removeTeamMember.mockRejectedValue(new Error('A team needs at least one owner. Make another member an owner first.'));
  await open();
  await userEvent.click(screen.getByRole('button', { name: 'Leave team' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }));
  await waitFor(() => expect(api.removeTeamMember).toHaveBeenCalledWith('t1', 'me'));
  expect(await screen.findByText(/at least one owner/)).toBeInTheDocument();
});

test('an owner deletes the team after confirming; invites need team.invites.manage', async () => {
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.deleteTeam.mockResolvedValue({});
  await open();
  expect(screen.getByRole('region', { name: 'Invitations' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Delete team' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteTeam).toHaveBeenCalledWith('t1'));
});

test('team invites: create shows the link, revoke works', async () => {
  setupTeam({ id: 'r-owner', name: 'owner' }, ALL);
  api.fetchTeamInvites.mockResolvedValue({
    invites: [{ id: 'i1', status: 'active', team_role_name: 'member', site_role: 'user', team_id: 't1', uses: 0, max_uses: null, expires_at: '2099-01-01T00:00:00', note: 'n1' }],
  });
  api.createTeamInvite.mockResolvedValue({ id: 'i2', link: '/invite/abc' });
  api.revokeTeamInvite.mockResolvedValue({});
  await open();
  await userEvent.click(await screen.findByRole('button', { name: 'Revoke invitation n1' }));
  await waitFor(() => expect(api.revokeTeamInvite).toHaveBeenCalledWith('t1', 'i1'));
  await userEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Create invitation' }));
  await waitFor(() => expect(api.createTeamInvite).toHaveBeenCalledWith('t1', { expires_in_days: 7, team_role_id: 'r-member' }));
  expect((await within(dialog).findByLabelText('Invitation link')).value).toContain('/invite/abc');
});
