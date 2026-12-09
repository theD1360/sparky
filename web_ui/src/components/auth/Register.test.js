import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import Register from './Register';

jest.mock('../../services/api');
const mockRegister = jest.fn();
jest.mock('./AuthProvider', () => ({ useAuth: () => ({ register: mockRegister }) }));

const renderAt = (url) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[url]}>
          <Register />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
});

test('open sign-up shows the form', async () => {
  api.fetchRegistration.mockResolvedValue({ mode: 'open', first_user: false });
  renderAt('/register');
  expect(await screen.findByLabelText(/^Username/)).toBeInTheDocument();
  expect(screen.queryByText('Sign-up is by invitation')).not.toBeInTheDocument();
});

test('invite-only without a token shows the invitation notice instead of the form', async () => {
  api.fetchRegistration.mockResolvedValue({ mode: 'invite', first_user: false });
  renderAt('/register');
  expect(await screen.findByText('Sign-up is by invitation')).toBeInTheDocument();
  expect(screen.queryByLabelText(/^Username/)).not.toBeInTheDocument();
});

test('invite-only still shows the form for the first account', async () => {
  api.fetchRegistration.mockResolvedValue({ mode: 'invite', first_user: true });
  renderAt('/register');
  expect(await screen.findByLabelText(/^Username/)).toBeInTheDocument();
});

test('with an invite token the form is shown and the token is sent; backend errors are shown', async () => {
  api.fetchRegistration.mockResolvedValue({ mode: 'invite', first_user: false });
  mockRegister.mockResolvedValue({ success: false, error: 'This invitation has expired' });
  renderAt('/register?invite=tok123');
  await userEvent.type(await screen.findByLabelText(/^Username/), 'sam');
  await userEvent.type(screen.getByLabelText(/^Email/), 'sam@example.com');
  await userEvent.type(screen.getByLabelText(/^Password/), 'password-1234');
  await userEvent.type(screen.getByLabelText(/^Confirm password/), 'password-1234');
  await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
  await waitFor(() => expect(mockRegister).toHaveBeenCalledWith('sam', 'sam@example.com', 'password-1234', 'tok123'));
  expect(await screen.findByText('This invitation has expired')).toBeInTheDocument();
});
