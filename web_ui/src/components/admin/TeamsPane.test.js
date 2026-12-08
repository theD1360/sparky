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
  useAuth: () => ({ user: { id: 'me', username: 'me', roles: ['admin'], permissions: ['teams.manage'] }, token: 't' }),
}));

const team = (id, name, over = {}) => ({ id, name, slug: id, description: '', member_count: 1, ...over });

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

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminTeams.mockResolvedValue({ teams: [team('a', 'Alpha', { member_count: 3, description: 'First' }), team('b', 'Beta')] });
  api.fetchTeamRoles.mockResolvedValue({ roles: [] });
});

test('lists every team with its member count', async () => {
  renderPane();
  const row = (await screen.findByText('Alpha')).closest('tr');
  expect(within(row).getByText('3')).toBeInTheDocument();
  expect(screen.getByText('Beta')).toBeInTheDocument();
});

test('creates a team', async () => {
  api.createTeam.mockResolvedValue(team('c', 'Gamma'));
  renderPane();
  await screen.findByText('Alpha');
  await userEvent.click(screen.getByRole('button', { name: 'Create team' }));
  await userEvent.type(screen.getByLabelText('Team name'), 'Gamma');
  await userEvent.click(screen.getByRole('button', { name: 'Create' }));
  await waitFor(() => expect(api.createTeam).toHaveBeenCalledWith({ name: 'Gamma' }));
});

test('deleting a team asks first', async () => {
  api.deleteTeam.mockResolvedValue({});
  renderPane();
  await screen.findByText('Alpha');
  await userEvent.click(screen.getByRole('button', { name: 'Delete Alpha' }));
  expect(api.deleteTeam).not.toHaveBeenCalled();
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteTeam).toHaveBeenCalledWith('a'));
});

test('a refused delete shows the server message', async () => {
  api.deleteTeam.mockRejectedValue(new Error('Insufficient team permissions'));
  renderPane();
  await screen.findByText('Alpha');
  await userEvent.click(screen.getByRole('button', { name: 'Delete Beta' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  expect(await screen.findByText('Insufficient team permissions')).toBeInTheDocument();
});

test('opens a team detail', async () => {
  api.fetchTeam.mockResolvedValue(team('a', 'Alpha', { my_role: null, my_permissions: [] }));
  api.fetchTeamMembers.mockResolvedValue({ members: [] });
  renderPane();
  await screen.findByText('Alpha');
  await userEvent.click(screen.getByRole('button', { name: 'Open Alpha' }));
  expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();
  expect(screen.getByText('You are not a member of this team.')).toBeInTheDocument();
});

test('the Activity tab is there only with team.settings.manage', async () => {
  api.fetchTeamAudit.mockResolvedValue({ events: [], next_cursor: null });
  api.fetchTeamMembers.mockResolvedValue({ members: [] });
  api.fetchTeam.mockResolvedValue(team('a', 'Alpha', { my_role: { id: 'r', name: 'owner' }, my_permissions: ['team.settings.manage'] }));
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'Open Alpha' }));
  await userEvent.click(await screen.findByRole('tab', { name: 'Activity' }));
  await waitFor(() => expect(api.fetchTeamAudit).toHaveBeenCalledWith('a', expect.any(Object)));
  expect(await screen.findByText('No matching activity.')).toBeInTheDocument();
});

test('without team.settings.manage there is no Activity tab', async () => {
  api.fetchTeam.mockResolvedValue(team('a', 'Alpha', { my_role: { id: 'r', name: 'member' }, my_permissions: ['team.documents.write'] }));
  api.fetchTeamMembers.mockResolvedValue({ members: [] });
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'Open Alpha' }));
  await screen.findByRole('tab', { name: 'Overview' });
  expect(screen.queryByRole('tab', { name: 'Activity' })).not.toBeInTheDocument();
  expect(api.fetchTeamAudit).not.toHaveBeenCalled();
});
