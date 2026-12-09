import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import AuditRetentionSetting from './AuditRetentionSetting';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', roles: ['admin'], permissions: ['settings.manage'] }, token: 't' }),
}));

const renderIt = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <AuditRetentionSetting />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminSettings.mockResolvedValue({ registration_mode: 'open', team_creation: 'everyone', audit_retention_days: 365 });
});

test('shows the current retention and saves a new value', async () => {
  api.updateAdminSettings.mockResolvedValue({ registration_mode: 'open', team_creation: 'everyone', audit_retention_days: 90 });
  renderIt();
  const field = await screen.findByLabelText('Keep audit events for (days)');
  expect(field).toHaveValue(365);
  expect(screen.getByRole('button', { name: 'Save retention' })).toBeDisabled();
  await userEvent.clear(field);
  await userEvent.type(field, '90');
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }));
  await waitFor(() => expect(api.updateAdminSettings).toHaveBeenCalledWith({ audit_retention_days: 90 }));
});

test('refuses less than 30 days', async () => {
  renderIt();
  const field = await screen.findByLabelText('Keep audit events for (days)');
  await userEvent.clear(field);
  await userEvent.type(field, '10');
  expect(screen.getByText('Enter 30 to 3650 days.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Save retention' })).toBeDisabled();
  expect(api.updateAdminSettings).not.toHaveBeenCalled();
});

test('a failed save shows the server message', async () => {
  api.updateAdminSettings.mockRejectedValue(new Error('Not allowed'));
  renderIt();
  const field = await screen.findByLabelText('Keep audit events for (days)');
  await userEvent.clear(field);
  await userEvent.type(field, '60');
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }));
  expect(await screen.findByText('Not allowed')).toBeInTheDocument();
});
