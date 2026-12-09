import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { TeamDocumentsTab, TeamKnowledgeTab, TeamMcpTab, TeamSkillsTab } from './TeamSharingTabs';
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

const NOTES = [
  { id: 'n1', title: 'Release freeze', text: 'Starts Friday at noon', author: 'Ana', author_id: 'u2', updated_at: '2027-01-02T10:00:00Z', sources: ['https://wiki.example/f', 'javascript:alert(1)'] },
  { id: 'n2', title: 'Old process', text: 'Written by someone who left', author: 'deleted user', author_id: 'gone', updated_at: '2027-01-01T10:00:00Z' },
];

test('members without team.knowledge.write read team notes with author and date, and cannot change them', async () => {
  api.fetchTeamKnowledge.mockResolvedValue({ notes: NOTES, can_write: false });
  wrap(<TeamKnowledgeTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText('Release freeze')).toBeInTheDocument();
  expect(screen.getByText('Starts Friday at noon')).toBeInTheDocument();
  expect(screen.getByText(/By Ana/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'https://wiki.example/f' })).toBeInTheDocument();
  expect(screen.queryByText(/javascript:/)).not.toBeInTheDocument();
  expect(screen.getByText(/By deleted user/)).toBeInTheDocument();
  expect(screen.getByText(/team.knowledge.write/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add note' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/^Delete /)).not.toBeInTheDocument();
});

test('writers add a note', async () => {
  api.fetchTeamKnowledge.mockResolvedValue({ notes: [], can_write: true });
  api.createTeamNote.mockResolvedValue({});
  wrap(<TeamKnowledgeTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText('This team has no notes yet.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Add note' }));
  expect(await screen.findByText(/Every member of Acme can read this/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'Standup' } });
  fireEvent.change(screen.getByLabelText(/^Note/), { target: { value: 'At ten' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.createTeamNote).toHaveBeenCalledWith('t1', { title: 'Standup', text: 'At ten' }));
});

test('writers edit and delete a note', async () => {
  api.fetchTeamKnowledge.mockResolvedValue({ notes: NOTES, can_write: true });
  api.updateTeamNote.mockResolvedValue({});
  api.deleteTeamNote.mockResolvedValue({});
  wrap(<TeamKnowledgeTab teamId="t1" teamName="Acme" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Release freeze' }));
  fireEvent.change(await screen.findByLabelText(/^Note/), { target: { value: 'Starts Thursday' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateTeamNote).toHaveBeenCalledWith('t1', 'n1', { title: 'Release freeze', text: 'Starts Thursday' }));
  fireEvent.click(await screen.findByLabelText('Delete Old process'));
  expect(await screen.findByText(/removed for everyone in Acme/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteTeamNote).toHaveBeenCalledWith('t1', 'n2'));
});

test('searching asks the server for matching notes', async () => {
  api.fetchTeamKnowledge.mockResolvedValue({ notes: NOTES, can_write: false });
  wrap(<TeamKnowledgeTab teamId="t1" teamName="Acme" />);
  await screen.findByText('Release freeze');
  fireEvent.change(screen.getByLabelText('Search notes'), { target: { value: 'freeze' } });
  await waitFor(() => expect(api.fetchTeamKnowledge).toHaveBeenCalledWith('t1', 'freeze'));
});

test('a non-member sees an error, not the notes', async () => {
  api.fetchTeamKnowledge.mockRejectedValue(new Error('Not found'));
  wrap(<TeamKnowledgeTab teamId="t1" teamName="Acme" />);
  expect(await screen.findByText(/Not found|Failed to load the team knowledge/)).toBeInTheDocument();
});
