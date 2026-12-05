import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { redirectTo } from '../utils/redirectTo';
import { createAppTheme } from '../styles/themes';
import OAuthConsent from './OAuthConsent';

const userEvent = { click: (el) => fireEvent.click(el) };

jest.mock('../services/api');
jest.mock('../utils/redirectTo', () => ({ redirectTo: jest.fn() }));
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const pendingRequest = (over = {}) => ({
  id: 'r1',
  client_name: 'Claude',
  client_id: 'cid',
  redirect_host: 'claude.ai',
  expires_at: new Date(Date.now() + 600000).toISOString(),
  scopes: [
    { name: 'chat', description: 'Chat with Sparky.', sensitive: false, default: true, allowed: true },
    { name: 'memory:read', description: 'Read memory.', sensitive: false, default: false, allowed: true },
    { name: 'tools:run', description: 'Run tools.', sensitive: true, default: true, allowed: true },
    { name: 'admin', description: 'Administer.', sensitive: true, default: false, allowed: false },
  ],
  ...over,
});

const renderPage = (url = '/oauth/consent?req=r1') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[url]}>
          <OAuthConsent />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
});

describe('OAuthConsent', () => {
  test('shows a loading state, then the request', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    renderPage();
    expect(screen.getByText(/loading connection request/i)).toBeInTheDocument();
    expect(await screen.findByText('Claude wants to connect')).toBeInTheDocument();
    expect(screen.getByText('claude.ai')).toBeInTheDocument();
    expect(screen.getByText('diego')).toBeInTheDocument();
    expect(screen.getByText(/unverified/i)).toBeInTheDocument();
    expect(screen.queryByText(/\bverified by\b|\bis verified\b|\bofficial\b/i)).not.toBeInTheDocument();
    expect(api.fetchOAuthPending).toHaveBeenCalledWith('r1');
  });

  test('the redirect host is shown prominently next to the heading, even for a look-alike name', async () => {
    api.fetchOAuthPending.mockResolvedValue(
      pendingRequest({ client_name: 'Claude', redirect_host: 'evil.example.net' })
    );
    renderPage();
    const heading = await screen.findByRole('heading', { name: 'Claude wants to connect' });
    const destination = screen.getByTestId('redirect-destination');
    expect(destination).toHaveTextContent('Will send you to evil.example.net');
    // After the heading and before the warning and the permissions.
    const FOLLOWING = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(heading.compareDocumentPosition(destination) & FOLLOWING).toBeTruthy();
    expect(destination.compareDocumentPosition(screen.getByText(/is unverified/i)) & FOLLOWING).toBeTruthy();
    expect(destination.compareDocumentPosition(screen.getByRole('checkbox', { name: /^chat/ })) & FOLLOWING).toBeTruthy();
    expect(screen.getByText(/is unverified/i)).toBeInTheDocument();
  });

  test('scopes: defaults ticked, disallowed disabled with a reason, sensitive flagged', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    renderPage();
    await screen.findByText('Claude wants to connect');
    expect(screen.getByRole('checkbox', { name: /^chat/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /^memory:read/ })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: /^tools:run/ })).toBeChecked();
    const admin = screen.getByRole('checkbox', { name: /^admin/ });
    expect(admin).toBeDisabled();
    expect(admin).not.toBeChecked();
    expect(screen.getByText(/not allowed to grant this permission/i)).toBeInTheDocument();
    expect(screen.getAllByText('Sensitive').length).toBe(2);
  });

  test('a required scope is ticked, cannot be unticked, is labelled Required and is always sent', async () => {
    api.fetchOAuthPending.mockResolvedValue(
      pendingRequest({
        scopes: [
          { name: 'chats:read', description: 'Read chats.', sensitive: false, default: false, required: true, allowed: true },
          { name: 'memory', description: 'Memory.', sensitive: false, default: false, allowed: true },
        ],
      })
    );
    api.approveOAuthPending.mockResolvedValue({ redirect_url: 'https://claude.ai/cb?code=1' });
    renderPage();
    await screen.findByText('Claude wants to connect');
    const required = screen.getByRole('checkbox', { name: /^chats:read/ });
    expect(required).toBeChecked();
    expect(required).toBeDisabled();
    expect(screen.getByText('Required')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /^memory/ })).not.toBeDisabled();
    await userEvent.click(required);
    expect(required).toBeChecked();
    await userEvent.click(screen.getByRole('checkbox', { name: /^memory/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Allow' }));
    await waitFor(() => expect(redirectTo).toHaveBeenCalled());
    expect(api.approveOAuthPending).toHaveBeenCalledWith('r1', ['chats:read', 'memory']);
  });

  test('Allow posts the ticked scopes and navigates to the redirect url', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    api.approveOAuthPending.mockResolvedValue({ redirect_url: 'https://claude.ai/cb?code=1' });
    renderPage();
    await screen.findByText('Claude wants to connect');
    await userEvent.click(screen.getByRole('checkbox', { name: /^memory:read/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /^tools:run/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Allow' }));
    await waitFor(() => expect(redirectTo).toHaveBeenCalledWith('https://claude.ai/cb?code=1'));
    expect(api.approveOAuthPending).toHaveBeenCalledWith('r1', ['chat', 'memory:read']);
  });

  test('Allow is disabled when nothing is ticked', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    renderPage();
    await screen.findByText('Claude wants to connect');
    await userEvent.click(screen.getByRole('checkbox', { name: /^chat/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /^tools:run/ }));
    expect(screen.getByRole('button', { name: 'Allow' })).toBeDisabled();
  });

  test('a second click while the request is in flight does nothing', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    let resolve;
    api.approveOAuthPending.mockReturnValue(new Promise((r) => { resolve = r; }));
    renderPage();
    await screen.findByText('Claude wants to connect');
    await userEvent.click(screen.getByRole('button', { name: 'Allow' }));
    expect(screen.getByRole('button', { name: /allowing/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Deny' })).toBeDisabled();
    expect(api.approveOAuthPending).toHaveBeenCalledTimes(1);
    resolve({ redirect_url: 'https://claude.ai/cb' });
    await waitFor(() => expect(redirectTo).toHaveBeenCalled());
  });

  test('Deny posts deny and navigates', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    api.denyOAuthPending.mockResolvedValue({ redirect_url: 'https://claude.ai/cb?error=access_denied' });
    renderPage();
    await screen.findByText('Claude wants to connect');
    await userEvent.click(screen.getByRole('button', { name: 'Deny' }));
    await waitFor(() => expect(redirectTo).toHaveBeenCalledWith('https://claude.ai/cb?error=access_denied'));
    expect(api.approveOAuthPending).not.toHaveBeenCalled();
  });

  test('a failed approval shows the error and allows another try', async () => {
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    api.approveOAuthPending.mockRejectedValueOnce(new Error('Server broke'));
    renderPage();
    await screen.findByText('Claude wants to connect');
    await userEvent.click(screen.getByRole('button', { name: 'Allow' }));
    expect(await screen.findByText('Server broke')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Allow' })).toBeEnabled();
    expect(redirectTo).not.toHaveBeenCalled();
  });

  test('an unknown or expired request (404) says so', async () => {
    const error = Object.assign(new Error('Not found'), { status: 404 });
    api.fetchOAuthPending.mockRejectedValue(error);
    renderPage();
    expect(await screen.findByText('This request has expired')).toBeInTheDocument();
  });

  test('a missing req parameter is treated as expired without calling the server', () => {
    renderPage('/oauth/consent');
    expect(screen.getByText('This request has expired')).toBeInTheDocument();
    expect(api.fetchOAuthPending).not.toHaveBeenCalled();
  });

  test('a load error offers Retry', async () => {
    api.fetchOAuthPending.mockRejectedValueOnce(Object.assign(new Error('Boom'), { status: 500 }));
    api.fetchOAuthPending.mockResolvedValue(pendingRequest());
    renderPage();
    expect(await screen.findByText('Boom')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Claude wants to connect')).toBeInTheDocument();
  });
});
