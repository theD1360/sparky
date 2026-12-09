import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import TeamActivityTab from './TeamActivityTab';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({ useAuth: () => ({ user: { id: 'u1' }, token: 'tok' }) }));

const wrap = (ui) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme('light')}>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </ThemeProvider>
  );
};

const ev = (id, action, over = {}) => ({
  id, at: '2027-01-02T10:00:00+00:00', actor_id: 'u1', actor_name: 'olivia', action, target_type: 'team_note', target_id: id,
  target_name: 'Release freeze', team_id: 't1', details: {}, ip: null, ...over,
});

beforeEach(() => jest.resetAllMocks());

test('shows only the team activity, with the team id in every request', async () => {
  api.fetchTeamAudit.mockResolvedValue({ events: [ev('1', 'team.knowledge.create'), ev('2', 'team.member.add', { target_type: 'user', target_name: 'bob' })], next_cursor: null });
  wrap(<TeamActivityTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText('Added team knowledge')).toBeInTheDocument();
  expect(screen.getByText('Added a team member')).toBeInTheDocument();
  expect(screen.getByText('team_note: Release freeze')).toBeInTheDocument();
  expect(api.fetchTeamAudit).toHaveBeenCalledWith('t1', expect.any(Object));
  expect(api.fetchAdminAudit).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Export CSV' })).not.toBeInTheDocument();
});

test('filters by who and loads more', async () => {
  api.fetchTeamAudit.mockImplementation(async (id, params) =>
    params.before ? { events: [ev('9', 'team.delete')], next_cursor: null } : { events: [ev('1', 'invite.create')], next_cursor: 'c' }
  );
  wrap(<TeamActivityTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText('Created an invitation')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Load more' }));
  expect(await screen.findByText('Deleted a team')).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('Who (name or id)'), 'olivia');
  await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  await waitFor(() => expect(api.fetchTeamAudit).toHaveBeenLastCalledWith('t1', expect.objectContaining({ actor: 'olivia' })));
});

test('an empty team shows an empty state', async () => {
  api.fetchTeamAudit.mockResolvedValue({ events: [], next_cursor: null });
  wrap(<TeamActivityTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText('No matching activity.')).toBeInTheDocument();
});
