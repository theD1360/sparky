import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { createAppTheme } from '../styles/themes';
import InvitePage from './InvitePage';

jest.mock('../services/api');
let mockAuth;
jest.mock('../components/auth/AuthProvider', () => ({ useAuth: () => mockAuth }));

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/invite/tok']}>
          <Routes>
            <Route path="/invite/:token" element={<InvitePage />} />
            <Route path="/register" element={<div>register page</div>} />
            <Route path="/login" element={<div>login page</div>} />
            <Route path="/chat" element={<div>chat page</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

const signedOut = { isAuthenticated: false, loading: false, user: null, token: null };
const signedIn = { isAuthenticated: true, loading: false, user: { id: 'u', username: 'sam', permissions: [] }, token: 't' };

beforeEach(() => {
  jest.resetAllMocks();
  mockAuth = signedOut;
});

test('signed out: shows who invited you and offers sign up or log in', async () => {
  api.fetchInvitePreview.mockResolvedValue({ status: 'active', team_name: 'Alpha', invited_by: 'boss' });
  renderPage();
  expect(await screen.findByText('boss invited you to join the team Alpha.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Create an account' })).toHaveAttribute('href', '/register?invite=tok');
  expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/login');
  expect(screen.queryByRole('button', { name: 'Accept invitation' })).not.toBeInTheDocument();
});

test('signed in: accepting joins the team', async () => {
  mockAuth = signedIn;
  api.fetchInvitePreview.mockResolvedValue({ status: 'active', team_name: 'Alpha', invited_by: 'boss' });
  api.acceptInvite.mockResolvedValue({ joined: true, team_id: 't', team_name: 'Alpha' });
  renderPage();
  await userEvent.click(await screen.findByRole('button', { name: 'Accept invitation' }));
  await waitFor(() => expect(api.acceptInvite).toHaveBeenCalledWith('tok'));
  expect(await screen.findByText('You joined Alpha.')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Go to chat' }));
  expect(await screen.findByText('chat page')).toBeInTheDocument();
});

test('an accept error is shown', async () => {
  mockAuth = signedIn;
  api.fetchInvitePreview.mockResolvedValue({ status: 'active', team_name: null, invited_by: null });
  api.acceptInvite.mockRejectedValue(new Error('This invitation has expired'));
  renderPage();
  await userEvent.click(await screen.findByRole('button', { name: 'Accept invitation' }));
  expect(await screen.findByText('This invitation has expired')).toBeInTheDocument();
});

test.each([
  ['expired', /has expired/],
  ['revoked', /was revoked/],
  ['used_up', /maximum number of times/],
])('a %s invitation cannot be used', async (status, text) => {
  api.fetchInvitePreview.mockResolvedValue({ status, team_name: 'Alpha', invited_by: 'boss' });
  renderPage();
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Create an account' })).not.toBeInTheDocument();
});

test('an unknown link says it is not valid', async () => {
  api.fetchInvitePreview.mockRejectedValue(Object.assign(new Error('Invitation not found'), { status: 404 }));
  renderPage();
  expect(await screen.findByText(/not valid/)).toBeInTheDocument();
});
