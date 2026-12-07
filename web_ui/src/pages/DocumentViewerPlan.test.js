import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { createAppTheme } from '../styles/themes';
import DocumentViewer from './DocumentViewer';

jest.mock('../services/api');
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const steps = (statuses = ['pending', 'pending', 'pending']) =>
  ['Create the repo', 'Write the config', 'Deploy'].map((text, i) => ({
    id: `s${i + 1}`,
    text,
    status: statuses[i],
    note: i === 0 && statuses[0] === 'completed' ? 'done in chat 1' : '',
    updated_at: null,
  }));

const plan = (over = {}) => ({
  id: 'p1',
  name: 'move-blog.md',
  title: 'Move the blog',
  goal: 'Serve the blog as a **static** site.',
  status: 'draft',
  reviewed: false,
  active_chat_id: null,
  steps: steps(),
  step_counts: { total: 3, pending: 3, in_progress: 0, completed: 0, skipped: 0 },
  chats: [],
  ...over,
});

const doc = (over = {}) => ({
  id: 'p1',
  filename: 'move-blog.md',
  ext: 'md',
  chunks: 1,
  chars: 200,
  bytes: 300,
  stored: false,
  source: 'generated',
  reviewed: false,
  kind: 'plan',
  plan_status: 'draft',
  uploaded_at: '2026-12-01T10:00:00Z',
  passages: [{ index: 0, passage: 1, heading: 'Move the blog', text: 'Some passage text' }],
  ...over,
});

const State = () => <div data-testid="state">{JSON.stringify(useLocation().state)}</div>;

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/documents/p1']}>
          <Routes>
            <Route path="/documents/:docId" element={<DocumentViewer />} />
            <Route path="/chat" element={<State />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchDocument.mockResolvedValue(doc());
  api.fetchPlan.mockResolvedValue(plan());
});

test('a plan opens on a Plan tab with its status, goal and steps', async () => {
  renderPage();
  expect(await screen.findByRole('tab', { name: 'Plan', selected: true })).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Passages' })).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Original' })).toBeNull(); // not stored: no preview
  const stepsList = await screen.findByRole('list', { name: 'Steps' });
  expect(within(stepsList).getAllByRole('listitem')).toHaveLength(3);
  expect(within(stepsList).getByText('1. Create the repo')).toBeInTheDocument();
  expect(screen.getByText('static').tagName).toBe('STRONG'); // the goal is safe Markdown
  expect(screen.getByText('0 of 3 steps done')).toBeInTheDocument();
  expect(screen.getByText(/This plan is a draft/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Run in a new chat' })).toBeNull();
});

test('Approve calls the API and the plan can then be run in a new chat', async () => {
  api.approvePlan.mockResolvedValue(plan({ status: 'approved', reviewed: true }));
  renderPage();
  const approve = await screen.findByRole('button', { name: 'Approve' });
  api.fetchPlan.mockResolvedValue(plan({ status: 'approved', reviewed: true })); // what the refetch after approving reads
  fireEvent.click(approve);
  await waitFor(() => expect(api.approvePlan).toHaveBeenCalledWith('p1'));
  const run = await screen.findByRole('button', { name: 'Run in a new chat' });
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  fireEvent.click(run);
  expect(await screen.findByTestId('state')).toHaveTextContent('{"runPlan":"move-blog.md"}');
});

test('a running plan shows step status and notes and the chats that worked on it; Abandon calls the API', async () => {
  api.fetchPlan.mockResolvedValue(
    plan({
      status: 'in_progress',
      steps: steps(['completed', 'in_progress', 'pending']),
      step_counts: { total: 3, pending: 1, in_progress: 1, completed: 1, skipped: 0 },
      active_chat_id: 'chat-2',
      chats: [
        { chat_id: 'chat-1', started_at: '2026-12-01T10:00:00Z', ended_at: '2026-12-02T10:00:00Z', note: 'moved to another chat' },
        { chat_id: 'chat-2', started_at: '2026-12-02T10:00:00Z', ended_at: null, note: '' },
      ],
    })
  );
  api.abandonPlan.mockResolvedValue(plan({ status: 'abandoned' }));
  renderPage();
  const list = await screen.findByRole('list', { name: 'Steps' });
  expect(within(list).getByTitle('Completed')).toBeInTheDocument();
  expect(within(list).getByLabelText('In progress')).toBeInTheDocument();
  expect(within(list).getByTitle('Pending')).toBeInTheDocument();
  expect(within(list).getByText('done in chat 1')).toBeInTheDocument();
  expect(screen.getByText('1 of 3 steps done')).toBeInTheDocument();
  const chats = screen.getByRole('list', { name: 'Chats that worked on this plan' });
  expect(within(chats).getAllByRole('link')[1]).toHaveAttribute('href', '/chat/chat-2');
  expect(within(chats).getByText(/running now/)).toBeInTheDocument();
  expect(within(chats).getByText(/moved to another chat/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Abandon' }));
  await waitFor(() => expect(api.abandonPlan).toHaveBeenCalledWith('p1'));
});

test('a refused change shows the reason and plan text is not turned into HTML', async () => {
  api.fetchPlan.mockResolvedValue(
    plan({ steps: [{ id: 's1', text: '<img src=x onerror=alert(1)> do it', status: 'pending', note: '' }], step_counts: { total: 1 } })
  );
  api.approvePlan.mockRejectedValue(Object.assign(new Error('x'), { detail: 'A plan that is abandoned cannot be approved' }));
  renderPage();
  expect(await screen.findByText('1. <img src=x onerror=alert(1)> do it')).toBeInTheDocument();
  expect(screen.queryAllByRole('img').filter((el) => el.tagName === 'IMG')).toHaveLength(0); // only the status icons (svg)
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(await screen.findByText('A plan that is abandoned cannot be approved')).toBeInTheDocument();
});

test('a done or abandoned plan cannot be run or abandoned again', async () => {
  api.fetchPlan.mockResolvedValue(plan({ status: 'done', steps: steps(['completed', 'completed', 'skipped']), step_counts: { total: 3, completed: 2, skipped: 1 } }));
  renderPage();
  expect(await screen.findByText('3 of 3 steps done')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Run in a new chat' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Abandon' })).toBeNull();
});

test('an ordinary document has no Plan tab', async () => {
  api.fetchDocument.mockResolvedValue(doc({ kind: null, plan_status: undefined }));
  renderPage();
  expect(await screen.findByText('Some passage text')).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Plan' })).toBeNull();
  expect(api.fetchPlan).not.toHaveBeenCalled();
});
