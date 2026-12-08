import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import SignUpSettings from './SignUpSettings';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', roles: ['admin'], permissions: ['settings.manage'] }, token: 't' }),
}));

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <SignUpSettings />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminSettings.mockResolvedValue({ registration_mode: 'open', team_creation: 'everyone' });
});

test('shows the current modes', async () => {
  renderPane();
  expect(await screen.findByRole('combobox', { name: 'Registration' })).toHaveTextContent('Open');
  expect(screen.getByRole('combobox', { name: 'Team creation' })).toHaveTextContent('Everyone');
});

test('switching to invite only saves the registration mode', async () => {
  api.updateAdminSettings.mockImplementation(async () => {
    api.fetchAdminSettings.mockResolvedValue({ registration_mode: 'invite', team_creation: 'everyone' });
    return { registration_mode: 'invite', team_creation: 'everyone' };
  });
  renderPane();
  await userEvent.click(await screen.findByRole('combobox', { name: 'Registration' }));
  await userEvent.click(within(await screen.findByRole('listbox')).getByText('Invite only'));
  await waitFor(() => expect(api.updateAdminSettings).toHaveBeenCalledWith({ registration_mode: 'invite' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Registration' })).toHaveTextContent('Invite only'));
});

test('restricting team creation saves it and a failure shows the message', async () => {
  api.updateAdminSettings.mockRejectedValue(new Error('Not allowed'));
  renderPane();
  await userEvent.click(await screen.findByRole('combobox', { name: 'Team creation' }));
  await userEvent.click(within(await screen.findByRole('listbox')).getByText('Admins only'));
  await waitFor(() => expect(api.updateAdminSettings).toHaveBeenCalledWith({ team_creation: 'admins' }));
  expect(await screen.findByText('Not allowed')).toBeInTheDocument();
});
