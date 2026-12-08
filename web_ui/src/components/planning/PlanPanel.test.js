import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import PlanPanel from './PlanPanel';
import { diffPlans } from './PlanCompare';
import { editBody, validateEdit } from './PlanEditor';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const steps = [
  { id: 's1', text: 'Create the repo', status: 'completed', note: '', updated_at: null },
  { id: 's2', text: 'Write the config', status: 'pending', note: '', updated_at: null },
  { id: 's3', text: 'Deploy', status: 'pending', note: '', updated_at: null },
];

const plan = (over = {}) => ({
  id: 'p1',
  plan_id: 'root1',
  name: 'move-blog.md',
  title: 'Move the blog',
  goal: 'Serve the blog as a **static** site.',
  approach: 'Use Hugo.',
  risks: '',
  success_criteria: 'The site is live.',
  status: 'approved',
  reviewed: true,
  active_chat_id: null,
  is_latest: true,
  latest_id: 'p1',
  version: 1,
  version_count: 1,
  proposal: null,
  proposed_for: null,
  steps,
  step_counts: { total: 3, pending: 2, in_progress: 0, completed: 1, skipped: 0 },
  chats: [],
  ...over,
});

const Where = () => {
  const location = useLocation();
  return (
    <div data-testid="where">
      {location.pathname}
      {JSON.stringify(location.state)}
    </div>
  );
};

const Panel = () => <PlanPanel docId="p1" />;

const renderPanel = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/documents/p1']}>
          <Routes>
            <Route path="/documents/:docId" element={<Panel />} />
            <Route path="/tasks" element={<Where />} />
          </Routes>
          <Where />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchPlan.mockResolvedValue(plan());
  api.fetchPlanVersions.mockResolvedValue([]);
});

describe('editing', () => {
  const openEditor = async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    return screen.findByRole('form', { name: 'Edit the plan' });
  };

  test('the editor starts from the plan: fields and steps, with Save and Cancel', async () => {
    const form = await openEditor();
    expect(within(form).getByLabelText('Title')).toHaveValue('Move the blog');
    expect(within(form).getByLabelText('Goal')).toHaveValue('Serve the blog as a **static** site.');
    expect(within(form).getByLabelText('Approach')).toHaveValue('Use Hugo.');
    expect(within(form).getByLabelText('Step 1')).toHaveValue('Create the repo');
    expect(within(form).getByLabelText('Step 3')).toHaveValue('Deploy');
    expect(within(form).getByRole('button', { name: 'Save' })).toBeInTheDocument();
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByRole('button', { name: 'Edit' })).toBeInTheDocument();
    expect(api.updatePlan).not.toHaveBeenCalled();
  });

  test('edit, reorder, add and remove steps, then Save sends ids for kept steps and opens the new version', async () => {
    api.updatePlan.mockResolvedValue(plan({ id: 'p2', version: 2, version_count: 2, latest_id: 'p2' }));
    const form = await openEditor();
    fireEvent.change(within(form).getByLabelText('Step 1'), { target: { value: 'Create the git repository' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Move step 3 up' })); // Deploy, then the config
    fireEvent.click(within(form).getByRole('button', { name: 'Add step' }));
    fireEvent.change(within(form).getByLabelText('Step 4'), { target: { value: 'Announce it' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Remove step 1' }));
    fireEvent.change(within(form).getByLabelText('Goal'), { target: { value: 'New goal' } });
    expect(within(form).getByLabelText('Step 1')).toHaveValue('Deploy');
    expect(within(form).getByRole('button', { name: 'Move step 1 up' })).toBeDisabled();
    expect(within(form).getByRole('button', { name: 'Move step 3 down' })).toBeDisabled();

    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.updatePlan).toHaveBeenCalledTimes(1));
    expect(api.updatePlan).toHaveBeenCalledWith('p1', {
      title: 'Move the blog',
      goal: 'New goal',
      approach: 'Use Hugo.',
      risks: '',
      success_criteria: 'The site is live.',
      steps: [{ id: 's3', text: 'Deploy' }, { id: 's2', text: 'Write the config' }, { text: 'Announce it' }],
    });
    // the new version has its own id: the viewer moves to it
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/documents/p2'));
  });

  test('a form with a problem is not sent and says what is wrong', async () => {
    const form = await openEditor();
    fireEvent.change(within(form).getByLabelText('Title'), { target: { value: '   ' } });
    fireEvent.change(within(form).getByLabelText('Step 1'), { target: { value: 'x'.repeat(301) } });
    fireEvent.click(within(form).getByRole('button', { name: 'Remove step 2' }));
    fireEvent.click(within(form).getByRole('button', { name: 'Remove step 2' }));
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await within(form).findByText('Give the plan a title.')).toBeInTheDocument();
    expect(within(form).getByText(/At most 300 characters/)).toBeInTheDocument();
    expect(api.updatePlan).not.toHaveBeenCalled();
    fireEvent.click(within(form).getByRole('button', { name: 'Remove step 1' }));
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await within(form).findByText('A plan needs at least one step.')).toBeInTheDocument();
  });

  test('a refusal from the server is shown and the form stays', async () => {
    api.updatePlan.mockRejectedValue(Object.assign(new Error('x'), { detail: 'This is not the latest version of the plan.' }));
    const form = await openEditor();
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('This is not the latest version of the plan.')).toBeInTheDocument();
    expect(screen.getByRole('form', { name: 'Edit the plan' })).toBeInTheDocument();
  });

  test('an abandoned plan, a draft proposal and an older version offer no Edit', async () => {
    api.fetchPlan.mockResolvedValue(plan({ status: 'abandoned' }));
    renderPanel();
    expect(await screen.findByText('Abandoned')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  });

  test('validateEdit and editBody', () => {
    const form = { title: 'T', goal: 'G', approach: '', risks: '', success_criteria: '', steps: [{ key: 'a', id: 's1', text: ' One ' }, { key: 'b', id: null, text: '' }, { key: 'c', id: null, text: 'Two' }] };
    expect(validateEdit(form)).toEqual({});
    expect(editBody(form).steps).toEqual([{ id: 's1', text: 'One' }, { text: 'Two' }]);
    expect(Object.keys(validateEdit({ ...form, goal: '', steps: [] }))).toEqual(['goal', 'steps']);
  });
});

describe('versions', () => {
  test('an older version opens read-only with a link to the latest, and no buttons that change the plan', async () => {
    api.fetchPlan.mockResolvedValue(plan({ is_latest: false, latest_id: 'p9', version: 1, version_count: 3, status: 'superseded', status_at_replacement: 'approved' }));
    api.fetchPlanVersions.mockResolvedValue([]);
    renderPanel();
    expect(await screen.findByText('Superseded')).toBeInTheDocument();
    expect(screen.queryByText('Approved')).toBeNull();
    expect(await screen.findByText(/This is version 1 of 3, shown as it was. It is read-only./)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the latest' })).toHaveAttribute('href', '/documents/p9');
    for (const name of ['Edit', 'Approve', 'Run in a new chat', 'Schedule...', 'Abandon']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  test('the version list shows version, author and status; the others open', async () => {
    api.fetchPlan.mockResolvedValue(plan({ id: 'p1', version: 2, version_count: 2 }));
    api.fetchPlanVersions.mockResolvedValue([
      { id: 'p1', version: 2, created_at: '2026-12-03T10:00:00Z', author: 'user', status: 'approved', step_count: 3, is_latest: true, proposal: false, note: '' },
      { id: 'p0', version: 1, created_at: '2026-12-01T10:00:00Z', author: 'sparky', status: 'superseded', step_count: 2, is_latest: false, proposal: false, note: '' },
    ]);
    renderPanel();
    const list = await screen.findByRole('list', { name: 'Versions' });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Version 2 (this one)');
    expect(items[0]).toHaveTextContent('you');
    expect(items[0]).toHaveTextContent('current');
    expect(within(items[1]).getByRole('link', { name: 'Version 1' })).toHaveAttribute('href', '/documents/p0');
    expect(items[1]).toHaveTextContent('Sparky');
    expect(items[1]).toHaveTextContent('Superseded');
  });

  test('a plan with one version has no version list', async () => {
    renderPanel();
    await screen.findByText('Goal');
    expect(screen.queryByRole('list', { name: 'Versions' })).toBeNull();
  });
});

describe('a change Sparky proposed', () => {
  const proposalOf = (over = {}) => ({ id: 'q1', author: 'sparky', note: 'also announce', created_at: '2026-12-05T10:00:00Z', title: 'Move the blog', ...over });

  test('on the approved plan: the waiting change can be reviewed, compared or discarded', async () => {
    api.fetchPlan.mockImplementation(async (id) =>
      id === 'q1'
        ? plan({ id: 'q1', status: 'draft', proposed_for: 'p1', is_latest: false, steps: [...steps, { id: 's4', text: 'Announce', status: 'pending', note: '' }] })
        : plan({ proposal: proposalOf() })
    );
    api.deleteDocument.mockResolvedValue({ deleted: true, id: 'q1' });
    renderPanel();
    expect(await screen.findByText(/Sparky proposed a change to this plan: also announce/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review' })).toHaveAttribute('href', '/documents/q1');
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }));
    const dialog = await screen.findByRole('dialog', { name: 'Compare versions' });
    expect(await within(dialog).findByText('Announce')).toBeInTheDocument();
    expect(within(dialog).getByText('Added')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(api.deleteDocument).toHaveBeenCalledWith('q1'));
  });

  test('the proposal itself says what it is; Approve this change approves it; Discard goes back to the plan', async () => {
    api.fetchPlan.mockResolvedValue(plan({ id: 'p1', status: 'draft', proposed_for: 'base', is_latest: false, note: 'also announce' }));
    api.approvePlan.mockResolvedValue(plan());
    api.deleteDocument.mockResolvedValue({ deleted: true, id: 'p1' });
    renderPanel();
    expect(await screen.findByText(/Sparky proposed this change to/)).toBeInTheDocument();
    expect(screen.getByText(/also announce/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    expect(screen.queryByText(/read-only/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Approve this change' }));
    await waitFor(() => expect(api.approvePlan).toHaveBeenCalledWith('p1'));
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(api.deleteDocument).toHaveBeenCalledWith('p1'));
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/documents/base'));
  });
});

describe('scheduling', () => {
  test('Schedule... opens the Tasks page prefilled with the plan command carrying the stable plan id', async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Schedule...' }));
    const where = await screen.findAllByTestId('where');
    const text = where.map((w) => w.textContent).join(' ');
    expect(text).toContain('/tasks');
    expect(text).toContain('"prompt":"/execute-plan root1"');
    expect(text).toContain('"name":"Run plan: Move the blog"');
  });

  test('a draft cannot be scheduled (unattended runs take approved plans only)', async () => {
    api.fetchPlan.mockResolvedValue(plan({ status: 'draft' }));
    renderPanel();
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Schedule...' })).toBeNull();
  });

  test('a scheduled run in the chat list is labelled as one', async () => {
    api.fetchPlan.mockResolvedValue(
      plan({ status: 'in_progress', chats: [{ chat_id: 'run-1', started_at: '2026-12-02T08:00:00Z', ended_at: '2026-12-02T08:05:00Z', note: 'scheduled run', unattended: true }] })
    );
    renderPanel();
    const chats = await screen.findByRole('list', { name: 'Chats that worked on this plan' });
    expect(within(chats).getByRole('link', { name: /^Scheduled run started/ })).toHaveAttribute('href', '/chat/run-1');
  });
});

describe('the run log', () => {
  const log = [
    { step_id: 's2', step: 'Write the config', note: 'Config is in <b>site.toml</b> # not bold', status: '', chat_id: 'chat-9', at: '2026-12-02T09:30:00Z' },
    { step_id: 's1', step: 'Create the repo', note: 'Repo is blog-static', status: 'completed', chat_id: 'chat-9', at: '2026-12-02T09:00:00Z' },
  ];

  test('step notes show in the step list and the log is collapsed until opened', async () => {
    api.fetchPlan.mockResolvedValue(
      plan({ status: 'in_progress', steps: steps.map((s) => (s.id === 's1' ? { ...s, note: 'Repo is blog-static' } : s)), log })
    );
    renderPanel();
    const list = await screen.findByRole('list', { name: 'Steps' });
    expect(within(list).getByText('Repo is blog-static')).toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: 'Run log (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('list', { name: 'Run log' })).toBeNull();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const entries = within(screen.getByRole('list', { name: 'Run log' })).getAllByRole('listitem');
    expect(entries).toHaveLength(2);
    expect(entries[0]).toHaveTextContent('s2: Write the config');
    expect(entries[1]).toHaveTextContent('s1: Create the repo · completed');
    expect(within(entries[1]).getByText('Repo is blog-static')).toBeInTheDocument();
    expect(within(entries[0]).getByRole('link')).toHaveAttribute('href', '/chat/chat-9');
    fireEvent.click(toggle);
    expect(screen.queryByRole('list', { name: 'Run log' })).toBeNull();
  });

  test('a note is plain text: markup in it is shown, never rendered', async () => {
    api.fetchPlan.mockResolvedValue(plan({ status: 'in_progress', log }));
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Run log (2)' }));
    const entry = within(screen.getByRole('list', { name: 'Run log' })).getAllByRole('listitem')[0];
    expect(within(entry).getByText('Config is in <b>site.toml</b> # not bold')).toBeInTheDocument();
    expect(within(entry).queryByRole('heading')).toBeNull();
  });

  test('a plan without a log shows no Run log section', async () => {
    api.fetchPlan.mockResolvedValue(plan({ log: [] }));
    renderPanel();
    await screen.findByRole('list', { name: 'Steps' });
    expect(screen.queryByRole('button', { name: /^Run log/ })).toBeNull();
  });
});

describe('diffPlans', () => {
  test('lists changed fields and matches steps by id', () => {
    const before = plan({ goal: 'Old', steps: steps.map((s) => ({ ...s })) });
    const after = plan({
      goal: 'New',
      steps: [
        { id: 's1', text: 'Create the repo', status: 'pending' },
        { id: 's3', text: 'Deploy to prod', status: 'pending' },
        { id: 's4', text: 'Celebrate', status: 'pending' },
      ],
    });
    const diff = diffPlans(before, after);
    expect(diff.changed).toBe(true);
    expect(diff.fields.map((f) => f.name)).toEqual(['goal']);
    expect(diff.steps.map((s) => [s.kind, s.id])).toEqual([['same', 's1'], ['changed', 's3'], ['added', 's4'], ['removed', 's2']]);
    expect(diff.steps[1].was).toBe('Deploy');
    expect(diffPlans(before, before).changed).toBe(false);
  });
});
