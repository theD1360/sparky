import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import RolesPane from './RolesPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', roles: ['admin'], permissions: ['roles.manage'] }, token: 't' }),
}));

const SITE = ['users.view', 'users.manage', 'roles.manage'];
const catalog = [
  ...SITE.map((name) => ({ name, scope: 'site', description: `Can ${name}` })),
  { name: 'team.members.manage', scope: 'team', description: 'Manage team members' },
];
const role = (name, over = {}) => ({
  id: name, name, description: '', scope: 'site', builtin: false, permissions: [], user_count: 0, ...over,
});
const roles = () => [
  role('admin', { builtin: true, description: 'Everything', permissions: SITE, user_count: 1 }),
  role('user', { builtin: true }),
  role('auditor', { description: 'Reads users', permissions: ['users.view'], user_count: 2 }),
  role('helper', { permissions: ['users.view'] }),
  role('owner', { scope: 'team', builtin: true, permissions: ['team.members.manage'] }),
];

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <RolesPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminRoles.mockResolvedValue({ roles: roles() });
  api.fetchAdminPermissions.mockResolvedValue({ permissions: catalog });
});

test('groups roles by scope with a built-in badge and member counts', async () => {
  renderPane();
  const site = await screen.findByRole('region', { name: 'Site roles' });
  expect(within(site).getByText('auditor')).toBeInTheDocument();
  expect(within(site).getAllByText('Built-in')).toHaveLength(2);
  expect(within(site).getByText('3 permissions')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Team roles/ }));
  const team = await screen.findByRole('region', { name: 'Team roles' });
  expect(within(team).getByText('owner')).toBeInTheDocument();
});

test('delete is disabled for built-in and in-use roles, enabled and confirmed otherwise', async () => {
  api.deleteAdminRole.mockResolvedValue({});
  renderPane();
  await screen.findByText('auditor');
  expect(screen.getByRole('button', { name: 'Delete admin' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Delete auditor' })).toBeDisabled();
  const del = screen.getByRole('button', { name: 'Delete helper' });
  expect(del).toBeEnabled();
  await userEvent.click(del);
  expect(api.deleteAdminRole).not.toHaveBeenCalled();
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteAdminRole).toHaveBeenCalledWith('helper'));
});

test('creates a role with name, description, scope and ticked permissions', async () => {
  api.createAdminRole.mockResolvedValue(role('reviewer'));
  renderPane();
  await screen.findByText('auditor');
  await userEvent.click(screen.getByRole('button', { name: 'Create role' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText(/Name/), 'reviewer');
  await userEvent.type(within(dialog).getByLabelText('Description'), 'Reviews things');
  await userEvent.click(within(dialog).getByRole('checkbox', { name: /users\.view/ }));
  await userEvent.click(within(dialog).getByRole('checkbox', { name: /roles\.manage/ }));
  expect(within(dialog).queryByRole('checkbox', { name: /team\.members\.manage/ })).not.toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Create role' }));
  await waitFor(() =>
    expect(api.createAdminRole).toHaveBeenCalledWith({
      name: 'reviewer',
      description: 'Reviews things',
      scope: 'site',
      permissions: ['users.view', 'roles.manage'],
    })
  );
});

test('editing a custom role changes its permissions and the scope is fixed', async () => {
  api.updateAdminRole.mockResolvedValue(role('helper'));
  renderPane();
  await screen.findByText('helper');
  await userEvent.click(screen.getByRole('button', { name: 'Edit helper' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText(/Name/)).toBeEnabled();
  expect(within(dialog).getByRole('combobox', { name: 'Scope' })).toHaveAttribute('aria-disabled', 'true');
  expect(within(dialog).getByRole('checkbox', { name: /users\.view/ })).toBeChecked();
  await userEvent.click(within(dialog).getByRole('checkbox', { name: /users\.manage/ }));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(api.updateAdminRole).toHaveBeenCalledWith('helper', {
      description: '',
      permissions: ['users.view', 'users.manage'],
    })
  );
});

test('the built-in admin role is name-locked with every permission checked and locked', async () => {
  api.updateAdminRole.mockResolvedValue(role('admin'));
  renderPane();
  await screen.findByText('auditor');
  await userEvent.click(screen.getByRole('button', { name: 'Edit admin' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText(/Name/)).toBeDisabled();
  const boxes = within(dialog).getAllByRole('checkbox');
  expect(boxes).toHaveLength(3);
  boxes.forEach((b) => {
    expect(b).toBeChecked();
    expect(b).toBeDisabled();
  });
  await userEvent.type(within(dialog).getByLabelText('Description'), '!');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateAdminRole).toHaveBeenCalledWith('admin', { description: 'Everything!' }));
});

test('a backend refusal is shown in the dialog', async () => {
  api.createAdminRole.mockRejectedValue(Object.assign(new Error('x'), { status: 403, detail: "You can't grant a permission you don't have" }));
  renderPane();
  await screen.findByText('auditor');
  await userEvent.click(screen.getByRole('button', { name: 'Create role' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText(/Name/), 'x');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Create role' }));
  expect(await within(dialog).findByText(/can't grant a permission/)).toBeInTheDocument();
});
