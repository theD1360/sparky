import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import MessageList from './MessageList';
import PlanCard from './PlanCard';
import { PlanRunContext } from './PlanRunContext';
import { planRefs } from './planRefs';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const PID = '3f6b8c1e-1a2b-4c3d-8e4f-0123456789ab';
const SAVED = `Saved the plan as a draft in the collection 'Plans'.\nplan_id: ${PID}\nplan_name: move-blog.md\nsteps: 2\nThe chat now shows a plan card.`;

const plan = (over = {}) => ({
  id: PID,
  name: 'move-blog.md',
  title: 'Move the blog',
  goal: 'Serve it as a **static** site.',
  status: 'draft',
  steps: [
    { id: 's1', text: 'Create the repo', status: 'pending', note: '' },
    { id: 's2', text: 'Deploy', status: 'pending', note: '' },
  ],
  ...over,
});

const renderCard = (ui, run = null) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <PlanRunContext.Provider value={{ runPlan: run }}>{ui}</PlanRunContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchPlan.mockResolvedValue(plan());
});

describe('planRefs', () => {
  const call = (over = {}) => ({ role: 'tool', toolName: 'save_plan', args: { title: 'T' }, result: SAVED, callId: 'c1', ...over });

  test('finds the plan id in a save_plan result, once per plan', () => {
    expect(planRefs([call(), call({ callId: 'c2' })])).toEqual([{ planId: PID, callId: 'c1', args: { title: 'T' } }]);
  });

  test('reads a JSON-wrapped result and a tool_result entry', () => {
    expect(planRefs([call({ result: JSON.stringify({ result: SAVED }) })])).toHaveLength(1);
    expect(planRefs([{ role: 'tool_result', toolData: { name: 'save_plan' }, text: SAVED }])).toHaveLength(1);
  });

  test('finds the proposed version an update_plan_text result carries', () => {
    const UPDATED = `Saved the edit as a proposed new version of 'move-blog.md'.\nplan_id: ${PID}\nplan_name: move-blog.md`;
    expect(planRefs([call({ toolName: 'update_plan_text', result: UPDATED })])).toEqual([{ planId: PID, callId: 'c1', args: { title: 'T' } }]);
    expect(planRefs([call({ toolName: 'update_plan_text', result: 'Nothing changed: the plan already reads that way.\nplan_name: x' })])).toEqual([]);
  });

  test('ignores failures, other tools and a plan id in another tool result', () => {
    expect(planRefs([call({ result: 'Error: the title must be 1 to 120 characters. Nothing was saved.' })])).toEqual([]);
    expect(planRefs([call({ toolName: 'search_documents' })])).toEqual([]);
    expect(planRefs([{ role: 'assistant', text: `plan_id: ${PID}` }, { role: 'tool_use', toolName: 'save_plan' }])).toEqual([]);
  });
});

describe('PlanCard', () => {
  test('shows the title, goal as safe Markdown, steps and a draft\'s Approve / Open / Discard', async () => {
    renderCard(<PlanCard planId={PID} />);
    expect(await screen.findByRole('group', { name: 'Plan: Move the blog' })).toBeInTheDocument();
    expect(screen.getByText('static').tagName).toBe('STRONG');
    expect(screen.getByText('Create the repo')).toBeInTheDocument();
    expect(screen.getByText('Draft')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('href', `/documents/${PID}`);
    expect(screen.getByRole('button', { name: 'Discard' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run' })).toBeNull();
  });

  test('shows the tool call\'s own arguments until the plan has loaded', () => {
    api.fetchPlan.mockReturnValue(new Promise(() => {}));
    renderCard(<PlanCard planId={PID} args={{ title: 'From args', goal: 'g', steps: ['One', 'Two'] }} />);
    expect(screen.getByRole('group', { name: 'Plan: From args' })).toBeInTheDocument();
    expect(screen.getByText('Two')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  test('Approve calls the API; an approved plan offers Run, which sends it to the chat', async () => {
    const run = jest.fn();
    api.approvePlan.mockResolvedValue(plan({ status: 'approved' }));
    renderCard(<PlanCard planId={PID} />, run);
    const approve = await screen.findByRole('button', { name: 'Approve' });
    api.fetchPlan.mockResolvedValue(plan({ status: 'approved' })); // what the refetch after approving reads
    fireEvent.click(approve);
    await waitFor(() => expect(api.approvePlan).toHaveBeenCalledWith(PID));
    fireEvent.click(await screen.findByRole('button', { name: 'Run' }));
    expect(run).toHaveBeenCalledWith('move-blog.md');
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Discard' })).toBeNull();
  });

  test('no Run button when the chat cannot take a message', async () => {
    api.fetchPlan.mockResolvedValue(plan({ status: 'approved' }));
    renderCard(<PlanCard planId={PID} />, null);
    expect(await screen.findByText('Approved')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run' })).toBeNull();
  });

  test('a running plan can be continued here; its steps show their status', async () => {
    const run = jest.fn();
    api.fetchPlan.mockResolvedValue(
      plan({ status: 'in_progress', steps: [{ id: 's1', text: 'Create the repo', status: 'completed', note: '' }, { id: 's2', text: 'Deploy', status: 'in_progress', note: '' }] })
    );
    renderCard(<PlanCard planId={PID} />, run);
    fireEvent.click(await screen.findByRole('button', { name: 'Continue here' }));
    expect(run).toHaveBeenCalledWith('move-blog.md');
    expect(screen.getByTitle('Completed')).toBeInTheDocument();
    expect(screen.getByLabelText('In progress')).toBeInTheDocument();
  });

  test('Discard deletes the draft through the documents API and says so', async () => {
    api.deleteDocument.mockResolvedValue({ deleted: true, id: PID });
    renderCard(<PlanCard planId={PID} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(api.deleteDocument).toHaveBeenCalledWith(PID));
    expect(await screen.findByText('Plan discarded.')).toBeInTheDocument();
    expect(screen.queryByRole('group')).toBeNull();
  });

  test('a plan that no longer exists (or is not yours) shows a plain note', async () => {
    api.fetchPlan.mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }));
    renderCard(<PlanCard planId={PID} />);
    expect(await screen.findByText(/discarded, or is not available/)).toBeInTheDocument();
  });

  test('a failed action shows the server\'s reason', async () => {
    api.approvePlan.mockRejectedValue(Object.assign(new Error('x'), { detail: 'Plan not found' }));
    renderCard(<PlanCard planId={PID} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(await screen.findByText('Plan not found')).toBeInTheDocument();
  });

  test('step text is shown as text, never as HTML', async () => {
    api.fetchPlan.mockResolvedValue(plan({ steps: [{ id: 's1', text: '<img src=x onerror=alert(1)>', status: 'pending', note: '' }] }));
    renderCard(<PlanCard planId={PID} />);
    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(screen.queryAllByRole('img').filter((el) => el.tagName === 'IMG')).toHaveLength(0); // only the status icons (svg)
  });
});

test('the message list shows a plan card below the tool group of a save_plan call', async () => {
  const messages = [
    { role: 'user', text: '/make-plan move the blog' },
    { role: 'tool', toolName: 'save_plan', args: { title: 'Move the blog' }, result: SAVED, callId: 'c1', status: 'success' },
    { role: 'assistant', text: 'Saved it.' },
  ];
  renderCard(<MessageList messages={messages} isTyping={false} scrollRef={null} />);
  expect(await screen.findByRole('group', { name: 'Plan: Move the blog' })).toBeInTheDocument();
  expect(screen.getByText('Used 1 tool')).toBeInTheDocument();
});

describe('PlanCard for a change Sparky proposed', () => {
  const BASE = '11111111-2222-4333-8444-555555555555';
  const proposal = (over = {}) =>
    plan({
      status: 'draft',
      proposed_for: BASE,
      note: 'also announce',
      steps: [
        { id: 's1', text: 'Create the repo', status: 'pending', note: '' },
        { id: 's2', text: 'Deploy', status: 'pending', note: '' },
        { id: 's3', text: 'Announce', status: 'pending', note: '' },
      ],
      ...over,
    });

  test('says it is a proposed change that leaves the approved plan alone, with Approve change / Compare / Discard', async () => {
    api.fetchPlan.mockResolvedValue(proposal());
    renderCard(<PlanCard planId={PID} />, jest.fn());
    expect(await screen.findByRole('group', { name: 'Proposed change to plan: Move the blog' })).toBeInTheDocument();
    expect(screen.getByText(/keeps running, until you approve this change/)).toBeInTheDocument();
    expect(screen.getByText(/also announce/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve change' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Compare' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Discard' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Abandon' })).toBeNull();
  });

  test('Compare shows what the change adds, rewords and removes', async () => {
    api.fetchPlan.mockImplementation(async (id) =>
      id === BASE
        ? plan({ id: BASE, status: 'approved', goal: 'Old goal.', steps: [
            { id: 's1', text: 'Create the repo', status: 'completed', note: '' },
            { id: 's2', text: 'Write config', status: 'pending', note: '' },
            { id: 's4', text: 'Drop me', status: 'pending', note: '' },
          ] })
        : proposal({ goal: 'New goal.' })
    );
    renderCard(<PlanCard planId={PID} />, jest.fn());
    fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
    const dialog = await screen.findByRole('dialog', { name: 'Compare versions' });
    expect(await within(dialog).findByLabelText('Goal, current')).toHaveTextContent('Old goal.');
    expect(within(dialog).getByLabelText('Goal, proposed')).toHaveTextContent('New goal.');
    const changes = within(dialog).getByRole('list', { name: 'Step changes' });
    const rows = within(changes).getAllByRole('listitem').map((li) => li.textContent);
    expect(rows).toEqual([
      'UnchangedCreate the repo',
      'RewordedDeploywas: Write config',
      'AddedAnnounce',
      'RemovedDrop me',
    ]);
  });

  test('Approve change approves the proposed version by its id', async () => {
    api.fetchPlan.mockResolvedValue(proposal());
    api.approvePlan.mockResolvedValue(plan({ status: 'approved' }));
    renderCard(<PlanCard planId={PID} />, jest.fn());
    fireEvent.click(await screen.findByRole('button', { name: 'Approve change' }));
    await waitFor(() => expect(api.approvePlan).toHaveBeenCalledWith(PID));
  });

  test('Discard deletes only the proposed version', async () => {
    api.fetchPlan.mockResolvedValue(proposal());
    api.deleteDocument.mockResolvedValue({ deleted: true, id: PID });
    renderCard(<PlanCard planId={PID} />, jest.fn());
    fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(api.deleteDocument).toHaveBeenCalledWith(PID));
    expect(await screen.findByText('Plan discarded.')).toBeInTheDocument();
  });
});
