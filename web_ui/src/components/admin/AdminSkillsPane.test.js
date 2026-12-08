import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import AdminSkillsPane from './AdminSkillsPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'admin1', username: 'root' }, token: 'token' }),
}));

const item = (over = {}) => ({
  name: 'deep-dive',
  description: 'Explore a topic.',
  source: 'built-in',
  enabled: true,
  files: 2,
  bytes: 2048,
  overrides: null,
  ...over,
});

const listing = () => [item(), item({ name: 'solve-problem', description: 'Solve it.' }), item({ name: 'company-style', description: 'House style.', source: 'server', files: 1, bytes: 100 })];

const preview = (over = {}) => ({
  name: 'house-rules',
  description: 'House rules. Use for the company.',
  skill_md: '---\nname: house-rules\ndescription: House rules.\n---\n\n# House rules\nBe nice.',
  files: [{ path: 'SKILL.md', size: 90 }],
  warnings: [],
  source: 'upload',
  source_ref: 'house-rules.zip',
  total_bytes: 90,
  replaces: null,
  exists: false,
  ...over,
});

const renderPane = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <AdminSkillsPane />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchAdminSkills.mockResolvedValue(listing());
});

test('lists built-in and server skills with a switch for everyone', async () => {
  renderPane();
  expect(await screen.findByText('deep-dive')).toBeInTheDocument();
  expect(screen.getByText('company-style')).toBeInTheDocument();
  expect(screen.getAllByText('Built-in').length).toBeGreaterThan(0);
  expect(screen.getByText('Server')).toBeInTheDocument();
  expect(screen.getByRole('switch', { name: 'Use deep-dive for everyone' })).toBeChecked();
  // only server skills can be edited or deleted
  expect(screen.getByRole('button', { name: 'Edit company-style' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Edit deep-dive' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Delete deep-dive' })).toBeNull();
});

test('the switch turns a skill off for everyone through the admin API', async () => {
  api.setAdminSkillEnabled.mockResolvedValue({});
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('switch', { name: 'Use deep-dive for everyone' }));
  await waitFor(() => expect(api.setAdminSkillEnabled).toHaveBeenCalledWith('built-in', 'deep-dive', false));
});

test('a failed switch shows the reason and puts the switch back', async () => {
  api.setAdminSkillEnabled.mockRejectedValue(Object.assign(new Error('x'), { detail: 'Insufficient permissions. Required roles: admin' }));
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('switch', { name: 'Use deep-dive for everyone' }));
  expect(await screen.findByText(/Insufficient permissions/)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole('switch', { name: 'Use deep-dive for everyone' })).toBeChecked());
});

test('a server skill is deleted after a confirmation', async () => {
  api.deleteAdminSkill.mockResolvedValue({ deleted: true });
  renderPane();
  await screen.findByText('company-style');
  fireEvent.click(screen.getByRole('button', { name: 'Delete company-style' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Delete company-style?')).toBeInTheDocument();
  expect(api.deleteAdminSkill).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteAdminSkill).toHaveBeenCalledWith('company-style'));
});

test('add a server skill by upload: review, then save for everyone', async () => {
  api.previewAdminSkill.mockResolvedValue(preview({ replaces: 'built-in' }));
  api.saveAdminSkill.mockResolvedValue({ name: 'house-rules' });
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: 'Add server skill' }));
  const dialog = await screen.findByRole('dialog');
  const file = new File(['zip'], 'house-rules.zip', { type: 'application/zip' });
  userEvent.upload(within(dialog).getByLabelText('Skill file'), file);
  expect(await within(dialog).findByText('Review house-rules')).toBeInTheDocument();
  expect(api.previewAdminSkill).toHaveBeenCalledWith({ file });
  expect(api.previewSkill).not.toHaveBeenCalled(); // never the per-user endpoint
  expect(within(dialog).getByText(/replaces the built-in skill of the same name for everyone/)).toBeInTheDocument();
  expect(within(dialog).getByText(/on for every user/)).toBeInTheDocument();
  expect(api.saveAdminSkill).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save for everyone' }));
  await waitFor(() => expect(api.saveAdminSkill).toHaveBeenCalledWith({ file }));
  expect(api.saveSkill).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

test('add a server skill: Enter in the URL field fetches it', async () => {
  api.previewAdminSkill.mockResolvedValue(preview({ source: 'url', source_ref: `https://github.com/o/r@${'a'.repeat(40)}`, pinned_url: 'https://github.com/o/r' }));
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: 'Add server skill' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  const field = within(dialog).getByRole('textbox', { name: 'URL' });
  fireEvent.change(field, { target: { value: 'https://github.com/o/r' } });
  fireEvent.keyDown(field, { key: 'Enter' });
  await waitFor(() => expect(api.previewAdminSkill).toHaveBeenCalledWith({ url: 'https://github.com/o/r' }));
});

test('add a server skill from a URL', async () => {
  api.previewAdminSkill.mockResolvedValue(
    preview({ source: 'url', source_ref: `https://github.com/o/r@${'a'.repeat(40)}`, pinned_url: `https://github.com/o/r/tree/${'a'.repeat(40)}` })
  );
  api.saveAdminSkill.mockResolvedValue({});
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: 'Add server skill' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'URL' }), { target: { value: 'https://github.com/o/r' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Fetch and review' }));
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Save for everyone' }));
  await waitFor(() =>
    expect(api.saveAdminSkill).toHaveBeenCalledWith({
      url: `https://github.com/o/r/tree/${'a'.repeat(40)}`,
      expect_ref: `https://github.com/o/r@${'a'.repeat(40)}`,
    })
  );
});

test('a server skill with the same name cannot be saved again', async () => {
  api.previewAdminSkill.mockResolvedValue(preview({ exists: true }));
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: 'Add server skill' }));
  const dialog = await screen.findByRole('dialog');
  userEvent.upload(within(dialog).getByLabelText('Skill file'), new File(['x'], 'x.zip'));
  expect(await within(dialog).findByText(/There is already a server skill named house-rules/)).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Save for everyone' })).toBeDisabled();
});

test('editing a server skill reads it from the admin API and saves the whole SKILL.md', async () => {
  api.fetchAdminSkill.mockResolvedValue({
    ...item({ name: 'company-style', source: 'server' }),
    skill_md: '---\nname: company-style\ndescription: House style.\n---\nold',
    file_list: [{ path: 'SKILL.md', size: 80 }],
  });
  api.updateAdminSkill.mockResolvedValue({});
  renderPane();
  await screen.findByText('company-style');
  fireEvent.click(screen.getByRole('button', { name: 'Edit company-style' }));
  const box = await screen.findByRole('textbox', { name: 'SKILL.md' });
  await waitFor(() => expect(box.value).toContain('old'));
  expect(api.fetchSkill).not.toHaveBeenCalled();
  fireEvent.change(box, { target: { value: '---\nname: company-style\ndescription: House style.\n---\nnew' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(api.updateAdminSkill).toHaveBeenCalledWith('company-style', { skill_md: '---\nname: company-style\ndescription: House style.\n---\nnew' })
  );
});

test('a load failure (for example a non-admin) offers a retry', async () => {
  api.fetchAdminSkills.mockRejectedValueOnce(new Error('Insufficient permissions. Required roles: admin'));
  renderPane();
  expect(await screen.findByText(/Insufficient permissions/)).toBeInTheDocument();
  api.fetchAdminSkills.mockResolvedValue(listing());
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('deep-dive')).toBeInTheDocument();
});
