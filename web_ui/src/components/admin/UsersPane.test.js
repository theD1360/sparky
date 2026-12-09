import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import UsersPane from './UsersPane';

jest.mock('../../services/api');
let mockPermissions;
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', roles: [], permissions: mockPermissions }, token: 't' }),
}));

const user = (over = {}) => ({
  id: 'u1', username: 'alice', email: 'alice@example.com', is_active: true, is_verified: true,
  roles: ['user'], created_at: '2026-01-01T00:00:00', updated_at: '', ...over,
});
const role = (name, over = {}) => ({
  id: name, name, description: '', scope: 'site', builtin: false, permissions: [], user_count: 0, ...over,
});
const err = (message, status) => Object.assign(new Error(message), { status, detail: message });

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <UsersPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  mockPermissions = ['users.view', 'users.manage'];
  api.fetchAdminUsers.mockResolvedValue([user(), user({ id: 'u2', username: 'bob', email: 'bob@x.io', is_active: false, roles: ['admin'] })]);
  api.fetchAdminRoles.mockResolvedValue({
    roles: [role('admin', { builtin: true }), role('user', { builtin: true }), role('editor'), role('team-owner', { scope: 'team' })],
  });
});

test('lists users with role chips and filters by search and status', async () => {
  renderPane();
  expect(await screen.findByText('alice')).toBeInTheDocument();
  expect(screen.getByText('bob')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('Search users'), 'bob');
  expect(screen.queryByText('alice')).not.toBeInTheDocument();
  await userEvent.clear(screen.getByLabelText('Search users'));
  await userEvent.click(screen.getByRole('combobox', { name: 'Status' }));
  await userEvent.click(screen.getByRole('option', { name: 'Inactive' }));
  expect(screen.queryByText('alice')).not.toBeInTheDocument();
  expect(screen.getByText('bob')).toBeInTheDocument();
});

test('view-only users see the list without any action', async () => {
  mockPermissions = ['users.view'];
  renderPane();
  expect(await screen.findByText('alice')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Create user' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Edit alice/ })).not.toBeInTheDocument();
});

test('the role select offers the existing site roles only and creates the user with them', async () => {
  api.createAdminUser.mockResolvedValue(user({ id: 'u3', username: 'carol' }));
  renderPane();
  await screen.findByText('alice');
  await userEvent.click(screen.getByRole('button', { name: 'Create user' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText(/Username/), 'carol');
  await userEvent.type(within(dialog).getByLabelText(/Email/), 'carol@x.io');
  await userEvent.type(within(dialog).getByLabelText(/Password/), 'secret-pass');
  await userEvent.click(within(dialog).getByRole('combobox', { name: 'Roles' }));
  const options = screen.getAllByRole('option').map((o) => o.textContent);
  expect(options).toEqual(['admin', 'user', 'editor']);
  await userEvent.click(screen.getByRole('option', { name: 'editor' }));
  await userEvent.keyboard('{Escape}');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }));
  await waitFor(() =>
    expect(api.createAdminUser).toHaveBeenCalledWith(expect.objectContaining({ username: 'carol', roles: ['user', 'editor'] }))
  );
});

test('editing roles replaces them in one call and shows the backend refusal in the dialog', async () => {
  api.updateAdminUser.mockResolvedValue(user());
  api.setAdminUserRoles.mockRejectedValue(err("You cannot grant or remove role 'admin'", 403));
  renderPane();
  await screen.findByText('alice');
  await userEvent.click(screen.getByRole('button', { name: 'Edit alice' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.click(within(dialog).getByRole('combobox', { name: 'Roles' }));
  await userEvent.click(screen.getByRole('option', { name: 'admin' }));
  await userEvent.keyboard('{Escape}');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText(/cannot grant or remove role/)).toBeInTheDocument();
  expect(api.setAdminUserRoles).toHaveBeenCalledWith('u1', ['user', 'admin']);
  expect(api.assignAdminRole).not.toHaveBeenCalled();
});

test('saving without a role change does not call the roles endpoint', async () => {
  api.updateAdminUser.mockResolvedValue(user());
  renderPane();
  await screen.findByText('alice');
  await userEvent.click(screen.getByRole('button', { name: 'Edit alice' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateAdminUser).toHaveBeenCalled());
  expect(api.setAdminUserRoles).not.toHaveBeenCalled();
});

test('deleting asks first and shows a 409 last-admin message', async () => {
  api.deleteAdminUser.mockRejectedValue(err('This would leave the server without an active admin.', 409));
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'More actions for bob' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
  expect(api.deleteAdminUser).not.toHaveBeenCalled();
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  expect(await screen.findByText(/without an active admin/)).toBeInTheDocument();
  expect(api.deleteAdminUser).toHaveBeenCalledWith('u2');
});

test('deactivating is confirmed and sends is_active false', async () => {
  api.updateAdminUser.mockResolvedValue(user({ is_active: false }));
  renderPane();
  await userEvent.click(await screen.findByRole('button', { name: 'More actions for alice' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Deactivate' }));
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Deactivate' }));
  await waitFor(() => expect(api.updateAdminUser).toHaveBeenCalledWith('u1', { is_active: false }));
});
