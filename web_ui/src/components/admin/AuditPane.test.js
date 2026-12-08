import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { saveBlob } from '../../utils/documents';
import { createAppTheme } from '../../styles/themes';
import AuditPane from './AuditPane';

jest.mock('../../services/api');
jest.mock('../../utils/documents', () => ({ saveBlob: jest.fn() }));
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'me', roles: ['admin'], permissions: ['audit.view'] }, token: 't' }),
}));

const event = (id, action, over = {}) => ({
  id, at: '2027-01-02T10:00:00+00:00', actor_id: 'u1', actor_name: 'alice', action, target_type: 'user', target_id: 'x',
  target_name: `target-${id}`, team_id: null, details: { fields: ['password'] }, ip: '10.0.0.5', ...over,
});

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <AuditPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminAudit.mockResolvedValue({
    events: [event('1', 'user.update'), event('2', 'auth.login.failed', { actor_id: null, actor_name: null, details: { username: 'ghost' } })],
    next_cursor: null,
  });
  api.fetchAdminMcpAudit.mockResolvedValue({ calls: [], next_cursor: null });
});

test('lists events with readable labels, and expands the details', async () => {
  renderPane();
  expect(await screen.findByText('Updated a user')).toBeInTheDocument();
  expect(screen.getByText('Failed sign-in')).toBeInTheDocument();
  expect(screen.getByText('System or signed out')).toBeInTheDocument();
  expect(screen.queryByText('10.0.0.5')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Show details of Updated a user/ }));
  expect(screen.getByText('10.0.0.5')).toBeInTheDocument();
  expect(screen.getByText(/"password"/)).toBeInTheDocument();
});

test('applying filters refetches with them, and clearing drops them', async () => {
  renderPane();
  await screen.findByText('Updated a user');
  await userEvent.type(screen.getByLabelText('Who (name or id)'), 'alice');
  await userEvent.click(screen.getByRole('combobox', { name: 'Action' }));
  await userEvent.click(within(await screen.findByRole('listbox')).getByText('Roles'));
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  await waitFor(() =>
    expect(api.fetchAdminAudit).toHaveBeenLastCalledWith(expect.objectContaining({ actor: 'alice', action: 'role.' }))
  );
  await userEvent.click(screen.getByRole('button', { name: 'Clear' }));
  await waitFor(() => expect(api.fetchAdminAudit).toHaveBeenLastCalledWith(expect.objectContaining({ actor: '', action: '' })));
});

test('Load more fetches the next page with the cursor', async () => {
  api.fetchAdminAudit.mockImplementation(async (params) =>
    params.before === 'c1'
      ? { events: [event('3', 'role.delete')], next_cursor: null }
      : { events: [event('1', 'user.create')], next_cursor: 'c1' }
  );
  renderPane();
  expect(await screen.findByText('Created a user')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Load more' }));
  expect(await screen.findByText('Deleted a role')).toBeInTheDocument();
  expect(screen.getByText('Created a user')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
});

test('Export CSV downloads the filtered view', async () => {
  api.exportAdminAudit.mockResolvedValue(new Blob(['at\n']));
  renderPane();
  await screen.findByText('Updated a user');
  await userEvent.type(screen.getByLabelText('Who (name or id)'), 'alice');
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  await waitFor(() => expect(api.fetchAdminAudit).toHaveBeenLastCalledWith(expect.objectContaining({ actor: 'alice' })));
  await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));
  await waitFor(() => expect(saveBlob).toHaveBeenCalledWith(expect.any(Blob), 'sparky-audit-log.csv'));
  expect(api.exportAdminAudit).toHaveBeenCalledWith(expect.objectContaining({ actor: 'alice' }));
});

test('an export failure shows the message', async () => {
  api.exportAdminAudit.mockRejectedValue(new Error('Export failed (500)'));
  renderPane();
  await screen.findByText('Updated a user');
  await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));
  expect(await screen.findByText('Export failed (500)')).toBeInTheDocument();
});

test('the MCP app calls tab lists calls and filters by result', async () => {
  api.fetchAdminMcpAudit.mockResolvedValue({
    calls: [
      { id: 1, at: '2027-01-02T10:00:00+00:00', user_id: 'u1', user_name: 'alice', client_id: 'claude', tool: 'search_memory', scope: 'memory', args: { query: '[12 chars]' }, ok: true, error: null, chat_id: null, duration_ms: 42 },
      { id: 2, at: '2027-01-02T10:01:00+00:00', user_id: 'u1', user_name: 'alice', client_id: 'claude', tool: 'remember', scope: 'memory', args: {}, ok: false, error: 'boom', chat_id: null, duration_ms: 7 },
    ],
    next_cursor: null,
  });
  renderPane();
  await userEvent.click(screen.getByRole('tab', { name: 'MCP app calls' }));
  expect(await screen.findByText('search_memory')).toBeInTheDocument();
  expect(screen.getByText('Failed')).toBeInTheDocument();
  expect(screen.getByText('42 ms')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Show details of remember/ }));
  expect(screen.getByText('boom')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('combobox', { name: 'Result' }));
  await userEvent.click(within(await screen.findByRole('listbox')).getByText('Failed'));
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  await waitFor(() => expect(api.fetchAdminMcpAudit).toHaveBeenLastCalledWith(expect.objectContaining({ ok: 'false' })));
  // the events tab is not shown, and exporting belongs to it only
  expect(screen.queryByRole('button', { name: 'Export CSV' })).not.toBeInTheDocument();
});

test('a failed load offers a retry', async () => {
  api.fetchAdminAudit.mockRejectedValueOnce(new Error('Server down')).mockResolvedValue({ events: [event('1', 'user.create')], next_cursor: null });
  renderPane();
  expect(await screen.findByText('Server down')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Created a user')).toBeInTheDocument();
});
