import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import InvitesPane from './InvitesPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({
    user: { id: 'me', roles: ['admin'], permissions: ['invites.manage', 'teams.manage', 'roles.manage'] },
    token: 't',
  }),
}));
jest.mock('../chat/clipboard', () => ({ copyText: jest.fn().mockResolvedValue(true) }));

const future = '2099-01-01T00:00:00';
const invite = (id, status, over = {}) => ({
  id, status, team_id: null, team_name: null, team_role_name: null, site_role: 'user', uses: 0, max_uses: null,
  expires_at: future, note: id, ...over,
});

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <InvitesPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  require('../chat/clipboard').copyText.mockResolvedValue(true);
  api.fetchAdminInvites.mockResolvedValue({
    invites: [
      invite('live', 'active', { team_id: 't', team_name: 'Alpha', team_role_name: 'member', uses: 1, max_uses: 5 }),
      invite('old', 'expired'),
      invite('gone', 'revoked'),
      invite('full', 'used_up', { uses: 2, max_uses: 2 }),
    ],
  });
  api.fetchAdminTeams.mockResolvedValue({ teams: [{ id: 't', name: 'Alpha', member_count: 1 }] });
  api.fetchTeamRoles.mockResolvedValue({
    roles: [{ id: 'rm', name: 'member', builtin: true, permissions: [] }, { id: 'ro', name: 'owner', builtin: true, permissions: [] }],
  });
  api.fetchAdminRoles.mockResolvedValue({ roles: [{ id: '1', name: 'admin', scope: 'site' }, { id: '2', name: 'user', scope: 'site' }] });
});

test('shows each invitation with its status', async () => {
  renderPane();
  const table = await screen.findByRole('table', { name: 'Invitations' });
  expect(within(table).getByText('Active')).toBeInTheDocument();
  expect(within(table).getByText('Expired')).toBeInTheDocument();
  expect(within(table).getByText('Revoked')).toBeInTheDocument();
  expect(within(table).getByText('Used up')).toBeInTheDocument();
  expect(within(table).getByText('1 / 5')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Revoke invitation old' })).toBeDisabled();
});

test('revokes an active invitation', async () => {
  api.revokeAdminInvite.mockResolvedValue({});
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'Revoke invitation live' }));
  await waitFor(() => expect(api.revokeAdminInvite).toHaveBeenCalledWith('live'));
});

test('creates an invitation with a team, shows the link once and copies it', async () => {
  api.createAdminInvite.mockResolvedValue(invite('new', 'active', { link: '/invite/secret-token' }));
  renderPane();
  await screen.findByRole('table', { name: 'Invitations' });
  await userEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.selectOptions(within(dialog).getByLabelText('Team'), 't');
  await userEvent.selectOptions(await within(dialog).findByLabelText('Team role'), 'ro');
  await userEvent.clear(within(dialog).getByLabelText('Expires in (days)'));
  await userEvent.type(within(dialog).getByLabelText('Expires in (days)'), '3');
  await userEvent.type(within(dialog).getByLabelText('Max uses'), '2');
  await userEvent.type(within(dialog).getByLabelText('Note'), 'for Sam');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Create invitation' }));
  await waitFor(() =>
    expect(api.createAdminInvite).toHaveBeenCalledWith({
      expires_in_days: 3, max_uses: 2, note: 'for Sam', site_role: 'user', team_id: 't', team_role_id: 'ro',
    })
  );
  const link = await within(dialog).findByLabelText('Invitation link');
  expect(link.value).toContain('/invite/secret-token');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Copy link' }));
  expect(require('../chat/clipboard').copyText).toHaveBeenCalledWith(expect.stringContaining('/invite/secret-token'));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  await userEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
  expect(screen.queryByLabelText('Invitation link')).not.toBeInTheDocument();
});
