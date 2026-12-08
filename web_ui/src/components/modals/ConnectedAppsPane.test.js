import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import ConnectedAppsPane from './ConnectedAppsPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1' }, token: 'token' }),
}));

const app = (over = {}) => ({
  client_id: 'a',
  client_name: 'Claude Code',
  scopes: ['chats:read'],
  created_at: '2026-01-01T00:00:00Z',
  last_used_at: null,
  can_teach: false,
  ...over,
});

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ThemeProvider theme={createAppTheme('light')}>
        <ConnectedAppsPane />
      </ThemeProvider>
    </QueryClientProvider>
  );
};

const toggle = () => screen.findByRole('checkbox', { name: /Sparky learns from Claude Code/i });

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchOAuthApps.mockResolvedValue({ apps: [app()] });
});

describe('ConnectedAppsPane learning switch', () => {
  test('turning it on asks first, then saves', async () => {
    api.updateOAuthApp.mockResolvedValue(app({ can_teach: true }));
    renderPane();
    await userEvent.click(await toggle());
    expect(await screen.findByText(/Only turn this on for an app you control/)).toBeInTheDocument();
    expect(api.updateOAuthApp).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Turn on' }));
    await waitFor(() => expect(api.updateOAuthApp).toHaveBeenCalledWith('a', { can_teach: true }));
  });

  test('cancelling the confirmation changes nothing', async () => {
    renderPane();
    await userEvent.click(await toggle());
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(api.updateOAuthApp).not.toHaveBeenCalled();
    expect(await toggle()).not.toBeChecked();
  });

  test('turning it off needs no confirmation', async () => {
    api.fetchOAuthApps.mockResolvedValue({ apps: [app({ can_teach: true })] });
    api.updateOAuthApp.mockResolvedValue(app());
    renderPane();
    const box = await toggle();
    expect(box).toBeChecked();
    await userEvent.click(box);
    await waitFor(() => expect(api.updateOAuthApp).toHaveBeenCalledWith('a', { can_teach: false }));
    expect(screen.queryByText(/Only turn this on/)).not.toBeInTheDocument();
  });

  test('shows the server error and puts the switch back', async () => {
    api.updateOAuthApp.mockRejectedValue(new Error('App not found'));
    renderPane();
    await userEvent.click(await toggle());
    await userEvent.click(await screen.findByRole('button', { name: 'Turn on' }));
    expect(await screen.findByText('App not found')).toBeInTheDocument();
    await waitFor(async () => expect(await toggle()).not.toBeChecked());
  });
});
