import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import ToolsPane from './ToolsPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const tool = (name, description = `${name} desc`) => ({ name, description });

const listing = (over = {}) => ({
  builtin_tools: [tool('remember'), tool('search_memory')],
  system: [
    { name: 'files', description: 'File tools', transport: 'stdio', status: 'connected', error: null, tools: [tool('read_file'), tool('write_file')] },
    { name: 'legacy', url: 'https://old/mcp', transport: 'http' },
  ],
  extra: [
    { name: 'alpha', url: 'https://a/mcp', transport: 'sse', description: 'Alpha server', bearerToken: '***abcd', status: 'connected', error: null, tools: [tool('a_one')] },
    { name: 'beta', url: 'https://b/mcp', transport: 'streamable_http', status: 'failed', error: 'Connection refused', tools: [] },
    { name: 'gamma', url: 'https://g/mcp', transport: 'http', status: 'not_loaded', error: null, tools: [] },
  ],
  ...over,
});

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <ToolsPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchUserMcpServers.mockResolvedValue(listing());
});

test('renders status labels and tool counts', async () => {
  renderPane();
  expect(await screen.findByText('alpha')).toBeInTheDocument();
  expect(screen.getAllByText('2 tools').length).toBe(2); // built-in + files
  expect(screen.getByText('1 tool')).toBeInTheDocument(); // alpha
  expect(screen.getAllByText('Failed').length).toBe(2); // dot label + summary
  expect(screen.getAllByText('Not loaded').length).toBe(2);
  expect(screen.getAllByText('Connected').length).toBe(2);
  expect(screen.getAllByText('Always on').length).toBe(2);
});

test('an older server without status shows no dot and no tools', async () => {
  renderPane();
  await screen.findByText('legacy');
  expect(screen.getByText('https://old/mcp')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /legacy/ })).toBeNull();
});

test('expanding a server lists its tools', async () => {
  renderPane();
  await screen.findByText('alpha');
  expect(screen.queryByText('a_one')).toBeNull();
  const toggle = screen.getByRole('button', { name: /^alpha, expand/ });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  expect(await screen.findByText('a_one')).toBeInTheDocument();
  expect(screen.getByText('a_one desc')).toBeInTheDocument();
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
});

test('a failed server shows its error', async () => {
  renderPane();
  await screen.findByText('beta');
  fireEvent.click(screen.getByRole('button', { name: /^beta, expand/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Connection refused');
});

test('lists the built-in tools', async () => {
  renderPane();
  await screen.findByText('Built into Sparky');
  fireEvent.click(screen.getByRole('button', { name: /Sparky's own tools/ }));
  expect(screen.getByRole('button', { name: /Sparky's own tools/ })).toHaveAttribute('aria-expanded', 'true');
  expect(await screen.findByText('remember')).toBeInTheDocument();
  expect(screen.getByText('search_memory')).toBeInTheDocument();
});

test('add dialog validates and submits with the friendly transport mapped', async () => {
  api.createUserMcpServer.mockResolvedValue({});
  renderPane();
  await screen.findByText('alpha');
  fireEvent.click(screen.getAllByRole('button', { name: 'Add server' })[0]);
  const dialog = await screen.findByRole('dialog');
  const add = within(dialog).getByRole('button', { name: 'Add' });
  expect(add).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText(/^Name/), { target: { value: 'newsrv' } });
  expect(add).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText(/^URL/), { target: { value: ' https://n/mcp ' } });
  expect(add).toBeEnabled();
  fireEvent.mouseDown(within(dialog).getByLabelText('Connection type'));
  fireEvent.click(await screen.findByRole('option', { name: 'Server-sent events (SSE)' }));
  fireEvent.change(within(dialog).getByLabelText(/Bearer token/), { target: { value: 'secret' } });
  fireEvent.click(add);
  await waitFor(() => expect(api.createUserMcpServer).toHaveBeenCalled());
  expect(api.createUserMcpServer).toHaveBeenCalledWith('u1', {
    name: 'newsrv',
    url: 'https://n/mcp',
    transport: 'sse',
    bearerToken: 'secret',
    description: undefined,
  });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

const openEdit = async () => {
  await screen.findByText('alpha');
  fireEvent.click(screen.getByRole('button', { name: 'Options for alpha' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Edit' }));
  return screen.findByRole('dialog');
};

test('edit keeps a saved token by omitting bearerToken', async () => {
  api.updateUserMcpServer.mockResolvedValue({});
  renderPane();
  const dialog = await openEdit();
  expect(within(dialog).getByText('Edit alpha')).toBeInTheDocument();
  expect(within(dialog).getByLabelText(/^Name/)).toBeDisabled();
  expect(within(dialog).getByText('Token saved · ••••abcd')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateUserMcpServer).toHaveBeenCalled());
  const [, name, payload] = api.updateUserMcpServer.mock.calls[0];
  expect(name).toBe('alpha');
  expect(payload).toEqual({ url: 'https://a/mcp', transport: 'sse', description: 'Alpha server' });
  expect('bearerToken' in payload).toBe(false);
});

test('edit Replace sends the new token', async () => {
  api.updateUserMcpServer.mockResolvedValue({});
  renderPane();
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Replace' }));
  fireEvent.change(within(dialog).getByLabelText(/bearer token/i), { target: { value: 'fresh' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateUserMcpServer).toHaveBeenCalled());
  expect(api.updateUserMcpServer.mock.calls[0][2].bearerToken).toBe('fresh');
});

test('edit Remove sends an empty token', async () => {
  api.updateUserMcpServer.mockResolvedValue({});
  renderPane();
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateUserMcpServer).toHaveBeenCalled());
  expect(api.updateUserMcpServer.mock.calls[0][2].bearerToken).toBe('');
});

test('save errors stay in the dialog', async () => {
  api.updateUserMcpServer.mockRejectedValue(Object.assign(new Error('x'), { detail: 'URL not allowed' }));
  renderPane();
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText('URL not allowed')).toBeInTheDocument();
});

test('the connection check shows success and passes server_name when editing', async () => {
  api.testUserMcpServer.mockResolvedValue({ ok: true, tools: [tool('t1'), tool('t2')], error: null });
  renderPane();
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Test connection' }));
  expect(await within(dialog).findByText(/Connected · 2 tools/)).toBeInTheDocument();
  expect(within(dialog).getByText('t1, t2')).toBeInTheDocument();
  expect(api.testUserMcpServer).toHaveBeenCalledWith('u1', expect.objectContaining({ url: 'https://a/mcp', transport: 'sse', server_name: 'alpha' }));
  expect('bearerToken' in api.testUserMcpServer.mock.calls[0][1]).toBe(false);
});

test('the connection check shows a failure and a 422 detail', async () => {
  api.testUserMcpServer.mockResolvedValueOnce({ ok: false, tools: [], error: 'Timed out' });
  renderPane();
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Test connection' }));
  expect(await within(dialog).findByText('Timed out')).toBeInTheDocument();
  api.testUserMcpServer.mockRejectedValueOnce(Object.assign(new Error('x'), { status: 422, detail: 'Invalid URL' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Test connection' }));
  expect(await within(dialog).findByText('Invalid URL')).toBeInTheDocument();
});

test('Reload reloads, refetches and reports the result', async () => {
  api.reloadUserMcp.mockResolvedValue({ tools_loaded: 42 });
  renderPane();
  await screen.findByText('alpha');
  expect(api.fetchUserMcpServers).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
  expect(await screen.findByText('Reloaded · 42 tools')).toBeInTheDocument();
  expect(api.reloadUserMcp).toHaveBeenCalledWith('u1');
  await waitFor(() => expect(api.fetchUserMcpServers).toHaveBeenCalledTimes(2));
});

test('Reload shows the error', async () => {
  api.reloadUserMcp.mockRejectedValue(Object.assign(new Error('x'), { detail: 'Reload exploded' }));
  renderPane();
  await screen.findByText('alpha');
  fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
  expect(await screen.findByText('Reload exploded')).toBeInTheDocument();
});

test('Remove goes through the confirm dialog', async () => {
  api.deleteUserMcpServer.mockResolvedValue({});
  renderPane();
  await screen.findByText('alpha');
  fireEvent.click(screen.getByRole('button', { name: 'Options for alpha' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Remove alpha?')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
  await waitFor(() => expect(api.deleteUserMcpServer).toHaveBeenCalledWith('u1', 'alpha'));
});

test('empty state offers Add server', async () => {
  api.fetchUserMcpServers.mockResolvedValue(listing({ extra: [], builtin_tools: undefined }));
  renderPane();
  expect(await screen.findByText('No personal servers yet.')).toBeInTheDocument();
  expect(screen.queryByText('Built into Sparky')).toBeNull();
  expect(screen.getByRole('button', { name: 'Add server' })).toBeInTheDocument();
});
