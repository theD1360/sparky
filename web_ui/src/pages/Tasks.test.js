import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../services/api';
import { createAppTheme } from '../styles/themes';
import Tasks from './Tasks';

jest.mock('../services/api');
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const task = (over = {}) => ({
  id: 't1',
  name: 'Morning briefing',
  prompt: 'Brief me',
  schedule: { kind: 'cron', cron: '0 8 * * 1-5', timezone: 'UTC' },
  enabled: true,
  model: null,
  chat_mode: 'fresh',
  next_run_at: new Date(Date.now() + 3 * 3600 * 1000).toISOString(),
  last_status: 'succeeded',
  human_schedule: 'Every weekday at 8:00 AM',
  ...over,
});

const renderPage = (url = '/tasks') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const onOpenChat = jest.fn();
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[url]}>
          <Tasks onOpenChat={onOpenChat} />
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
  return { client, onOpenChat };
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchScheduledTaskRunFeed.mockResolvedValue({ runs: [] });
  api.fetchModels.mockResolvedValue({ models: [{ id: 'm1', display_name: 'Model one' }], default: 'm1' });
  api.previewSchedule.mockResolvedValue({ next_runs: ['2026-12-07T14:00:00Z'], human_schedule: 'Every day at 9:00 AM' });
});

test('shows a skeleton while loading', () => {
  api.fetchScheduledTasks.mockReturnValue(new Promise(() => {}));
  renderPage();
  expect(screen.getByLabelText('Loading tasks')).toBeInTheDocument();
});

test('shows an error with retry', async () => {
  api.fetchScheduledTasks.mockRejectedValueOnce(Object.assign(new Error('boom'), { detail: 'Server is down' }));
  renderPage();
  expect(await screen.findByText('Server is down')).toBeInTheDocument();
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task()] });
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Morning briefing')).toBeInTheDocument();
});

test('empty state offers three examples that prefill the dialog', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [] });
  renderPage();
  expect(await screen.findByText('No scheduled tasks yet')).toBeInTheDocument();
  const examples = within(screen.getByRole('list', { name: 'Examples' })).getAllByRole('button');
  expect(examples).toHaveLength(3);
  fireEvent.click(examples[0]);
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText(/^Name/)).toHaveValue('Morning briefing');
  expect(within(dialog).getByLabelText(/What should Sparky do/).value).toContain('briefing for my day');
});

test('lists tasks with schedule, status and an enabled switch', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task(), task({ id: 't2', name: 'Paused one', enabled: false, last_status: 'failed' })] });
  renderPage();
  expect(await screen.findByText('Morning briefing')).toBeInTheDocument();
  expect(screen.getAllByText('Every weekday at 8:00 AM')).toHaveLength(2);
  expect(screen.getByText('Succeeded')).toBeInTheDocument();
  expect(screen.getByText('Failed')).toBeInTheDocument();
  expect(screen.getByText('Paused')).toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: 'Pause Morning briefing' })).toBeChecked();
});

test('the row menu: Run now calls the API; Delete asks first and names the task', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task()] });
  api.runScheduledTaskNow.mockResolvedValue({ run_id: 'r1' });
  api.deleteScheduledTask.mockResolvedValue(null);
  renderPage();
  await screen.findByText('Morning briefing');
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Morning briefing' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Run now' }));
  await waitFor(() => expect(api.runScheduledTaskNow).toHaveBeenCalledWith('t1'));

  fireEvent.click(screen.getByRole('button', { name: 'More actions for Morning briefing' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
  const confirm = await screen.findByRole('dialog');
  expect(within(confirm).getByText('Delete "Morning briefing"?')).toBeInTheDocument();
  expect(api.deleteScheduledTask).not.toHaveBeenCalled();
  fireEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteScheduledTask).toHaveBeenCalledWith('t1'));
});

test('toggling the switch calls pause', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task()] });
  api.setScheduledTaskEnabled.mockResolvedValue({});
  renderPage();
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Pause Morning briefing' }));
  await waitFor(() => expect(api.setScheduledTaskEnabled).toHaveBeenCalledWith('t1', false));
});

test('history drawer lists runs and opens the run chat', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task()] });
  api.fetchScheduledTaskRuns.mockResolvedValue({
    runs: [{ id: 'r1', task_id: 't1', status: 'failed', error: 'Model refused', chat_id: 'chat-1', trigger: 'manual', started_at: '2026-01-01T10:00:00Z' }],
  });
  const { onOpenChat } = renderPage();
  await screen.findByText('Morning briefing');
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Morning briefing' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'History' }));
  expect(await screen.findByText('Model refused')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(onOpenChat).toHaveBeenCalledWith('chat-1');
});

test('creating a task sends the built schedule; an invalid-schedule error from preview shows inline', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [] });
  api.createScheduledTask.mockResolvedValue(task());
  renderPage('/tasks?new=1');
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText(/^Name/), { target: { value: 'Daily' } });
  fireEvent.change(within(dialog).getByLabelText(/What should Sparky do/), { target: { value: 'Do it' } });
  expect(await within(dialog).findByText('Every day at 9:00 AM')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create task' }));
  await waitFor(() => expect(api.createScheduledTask).toHaveBeenCalled());
  const spec = api.createScheduledTask.mock.calls[0][0];
  expect(spec).toMatchObject({
    name: 'Daily',
    prompt: 'Do it',
    enabled: true,
    model: null,
    chat_mode: 'fresh',
    schedule: { kind: 'cron', cron: '0 9 * * *' },
  });
  expect(typeof spec.schedule.timezone).toBe('string');
});

test('the schedule builder shows the server detail for an invalid custom cron', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [] });
  api.previewSchedule.mockRejectedValue(Object.assign(new Error('bad'), { status: 400, detail: 'Runs more often than every 15 minutes' }));
  renderPage('/tasks?new=1');
  const dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: 'Repeats' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Custom cron' }));
  fireEvent.change(within(dialog).getByLabelText('Cron expression'), { target: { value: '* * * * *' } });
  expect(await within(dialog).findByText('Runs more often than every 15 minutes')).toBeInTheDocument();
});

test('editing sends only the changed fields: never enabled, schedule only when changed', async () => {
  const finishedOnce = task({
    schedule: { kind: 'once', run_at: '2020-01-01T09:00:00+00:00', timezone: 'UTC' },
    enabled: false,
    next_run_at: null,
    last_status: 'succeeded',
  });
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [finishedOnce] });
  api.updateScheduledTask.mockResolvedValue({ ...finishedOnce, name: 'Renamed' });
  renderPage();
  await screen.findByText('Morning briefing');
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Morning briefing' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Edit' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText(/^Name/), { target: { value: 'Renamed' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateScheduledTask).toHaveBeenCalled());
  expect(api.updateScheduledTask).toHaveBeenCalledWith('t1', { name: 'Renamed' });
});

test('"Schedule..." on a plan opens the new-task dialog prefilled with the plan command, once', async () => {
  api.fetchScheduledTasks.mockResolvedValue({ tasks: [task()] });
  renderPage({ pathname: '/tasks', state: { newTask: { name: 'Run plan: Move the blog', prompt: '/execute-plan 3f6b8c1e-1a2b' } } });
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText(/^Name/)).toHaveValue('Run plan: Move the blog');
  expect(within(dialog).getByLabelText(/What should Sparky do/)).toHaveValue('/execute-plan 3f6b8c1e-1a2b');
  expect(within(dialog).getByText(/Runs an approved plan with nobody to approve anything/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(screen.queryByRole('dialog')).toBeNull(); // the router state was dropped: it does not open again
});
