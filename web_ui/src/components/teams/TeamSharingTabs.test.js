import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { TeamDocumentsTab, TeamMcpTab, TeamSkillsTab } from './TeamSharingTabs';
import * as api from '../../services/api';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({ useAuth: () => ({ user: { id: 'u1' }, token: 'tok' }) }));

const wrap = (ui) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
};

beforeEach(() => {
  jest.resetAllMocks();
});

test('members see team skills read-only', async () => {
  api.fetchTeamSkills.mockResolvedValue([{ name: 'triage', description: 'Triage bugs', enabled: true }]);
  wrap(<TeamSkillsTab teamId="t1" teamName="Acme" canManage={false} />);
  expect(await screen.findByText('triage')).toBeInTheDocument();
  expect(screen.getByText(/team.skills.manage/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add skill' })).not.toBeInTheDocument();
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
});

test('managers can switch a team skill', async () => {
  api.fetchTeamSkills.mockResolvedValue([{ name: 'triage', description: 'Triage bugs', enabled: false }]);
  api.patchTeamSkill.mockResolvedValue({});
  wrap(<TeamSkillsTab teamId="t1" teamName="Acme" canManage />);
  fireEvent.click(await screen.findByRole('switch', { name: /Use triage/ }));
  await waitFor(() => expect(api.patchTeamSkill).toHaveBeenCalledWith('t1', 'triage', { enabled: true }));
});

test('team MCP secrets are never shown, and a kept token is sent back masked', async () => {
  api.fetchTeamMcpServers.mockResolvedValue({
    servers: [{ name: 'crm', url: 'https://crm.example/mcp', has_bearer_token: true, bearerToken: '***', headers: {} }],
  });
  api.updateTeamMcpServer.mockResolvedValue({});
  wrap(<TeamMcpTab teamId="t1" teamName="Acme" canManage />);
  expect(await screen.findByText('crm')).toBeInTheDocument();
  expect(screen.getByText(/Token saved \(hidden\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(api.updateTeamMcpServer).toHaveBeenCalledWith('t1', 'crm', expect.objectContaining({ bearerToken: '***' }))
  );
});

test('documents tab is read-only without the write permission', async () => {
  api.fetchTeamCollections.mockResolvedValue([{ id: 'c1', name: 'Policies', documents: 2 }]);
  wrap(<TeamDocumentsTab teamId="t1" teamName="Acme" canWrite={false} />);
  expect(await screen.findByText('Policies')).toBeInTheDocument();
  expect(screen.queryByLabelText('Delete Policies')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add collection' })).not.toBeInTheDocument();
});

test('deleting a team collection warns about its documents', async () => {
  api.fetchTeamCollections.mockResolvedValue([{ id: 'c1', name: 'Policies', documents: 2 }]);
  wrap(<TeamDocumentsTab teamId="t1" teamName="Acme" canWrite />);
  fireEvent.click(await screen.findByLabelText('Delete Policies'));
  expect(await screen.findByText(/its 2 documents/)).toBeInTheDocument();
});
