import React from 'react';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '@mui/material/styles';
import * as api from '../../services/api';
import { createAppTheme } from '../../styles/themes';
import SkillsPane from './SkillsPane';

jest.mock('../../services/api');
jest.mock('../auth/AuthProvider', () => ({
  useAuth: () => ({ user: { id: 'u1', username: 'diego' }, token: 'token' }),
}));

const skill = (over = {}) => ({
  name: 'deep-dive',
  description: 'Explore a topic.',
  source: 'built-in',
  enabled: true,
  in_prompt: true,
  overridden_by: null,
  refused: false,
  files: 1,
  bytes: 120,
  ...over,
});

const listing = () => [
  skill(),
  skill({ name: 'company-style', description: 'House style.', source: 'server' }),
  skill({ name: 'my-skill', description: 'Mine.', source: 'user', enabled: false, in_prompt: false, origin: 'upload', source_ref: 'my-skill.zip', version: 1 }),
];

const detail = (over = {}) => ({
  ...skill(),
  skill_md: '---\nname: deep-dive\ndescription: Explore a topic.\n---\n\n# Deep dive\n\nRead **carefully**.\n\n<script>alert(1)</script>',
  file_list: [
    { path: 'SKILL.md', size: 150 },
    { path: 'ref/guide.md', size: 2048 },
  ],
  ...over,
});

const preview = (over = {}) => ({
  name: 'new-skill',
  description: 'A new one. Use when new.',
  skill_md: '---\nname: new-skill\ndescription: A new one.\n---\n\n# New skill\nSteps.',
  files: [{ path: 'SKILL.md', size: 90 }],
  warnings: [],
  source: 'upload',
  source_ref: 'new-skill.zip',
  total_bytes: 90,
  replaces: null,
  exists: false,
  ...over,
});

const renderPane = (props = {}) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <QueryClientProvider client={client}>
        <SkillsPane {...props} />
      </QueryClientProvider>
    </ThemeProvider>
  );
};

beforeEach(() => {
  jest.resetAllMocks();
  api.fetchSkills.mockResolvedValue(listing());
  api.fetchSkill.mockResolvedValue(detail());
});

test('groups skills as built-in, server and yours, with switches', async () => {
  renderPane();
  expect(await screen.findByText('deep-dive')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Built-in' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Server' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Yours' })).toBeInTheDocument();
  expect(screen.getByText('Explore a topic.')).toBeInTheDocument();
  expect(screen.getByText('Uploaded from my-skill.zip')).toBeInTheDocument();
  expect(screen.getByRole('switch', { name: 'Use deep-dive' })).toBeChecked();
  expect(screen.getByRole('switch', { name: 'Use my-skill' })).not.toBeChecked();
});

test('the server group is left out when the admin added none', async () => {
  api.fetchSkills.mockResolvedValue([skill()]);
  renderPane();
  await screen.findByText('deep-dive');
  expect(screen.queryByRole('heading', { name: 'Server' })).toBeNull();
  expect(screen.getByText('You have not added any skills.')).toBeInTheDocument();
});

test('the switch turns a skill on and off through the API', async () => {
  api.patchSkill.mockResolvedValue({});
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getByRole('switch', { name: 'Use my-skill' }));
  await waitFor(() => expect(api.patchSkill).toHaveBeenCalledWith('user', 'my-skill', { enabled: true }));
  fireEvent.click(screen.getByRole('switch', { name: 'Use deep-dive' }));
  await waitFor(() => expect(api.patchSkill).toHaveBeenCalledWith('built-in', 'deep-dive', { enabled: false }));
});

test('a failed switch shows the reason and puts the switch back', async () => {
  api.patchSkill.mockRejectedValue(Object.assign(new Error('x'), { detail: 'You can have at most 50 skills enabled' }));
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getByRole('switch', { name: 'Use my-skill' }));
  expect(await screen.findByText('You can have at most 50 skills enabled')).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole('switch', { name: 'Use my-skill' })).not.toBeChecked());
});

test('expanding a skill shows its SKILL.md as markdown, without raw HTML, and its files', async () => {
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: /^deep-dive, show instructions/ }));
  expect(await screen.findByRole('heading', { name: 'Deep dive' })).toBeInTheDocument();
  expect(screen.getByText('carefully').tagName).toBe('STRONG');
  expect(screen.getByText(/name: deep-dive/)).toBeInTheDocument(); // the frontmatter, as text
  expect(screen.getByText('ref/guide.md')).toBeInTheDocument();
  expect(screen.getByText('2.0 KB')).toBeInTheDocument();
  expect(screen.getByText('2 files')).toBeInTheDocument();
  // raw HTML in a skill is shown as text, never turned into elements
  expect(screen.getByText(/<script>alert\(1\)<\/script>/).tagName).not.toBe('SCRIPT');
  expect(api.fetchSkill).toHaveBeenCalledWith('built-in', 'deep-dive');
  // built-in skills have no Edit / Delete
  expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
});

test('your own skill can be deleted after a confirmation', async () => {
  api.fetchSkill.mockResolvedValue(detail({ name: 'my-skill', source: 'user' }));
  api.deleteSkill.mockResolvedValue({ deleted: true });
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getByRole('button', { name: /^my-skill, show instructions/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Delete my-skill?')).toBeInTheDocument();
  expect(api.deleteSkill).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteSkill).toHaveBeenCalledWith('my-skill'));
});

test('your own skill can be edited as a whole SKILL.md', async () => {
  api.fetchSkill.mockResolvedValue(detail({ name: 'my-skill', source: 'user', skill_md: '---\nname: my-skill\ndescription: Mine.\n---\nold body' }));
  api.updateSkill.mockResolvedValue({});
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getByRole('button', { name: /^my-skill, show instructions/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  const box = await screen.findByRole('textbox', { name: 'SKILL.md' });
  await waitFor(() => expect(box.value).toContain('old body'));
  fireEvent.change(box, { target: { value: '---\nname: my-skill\ndescription: Mine.\n---\nnew body' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(api.updateSkill).toHaveBeenCalledWith('my-skill', { skill_md: '---\nname: my-skill\ndescription: Mine.\n---\nnew body' })
  );
});

test('upload: choose a file, read the review, then save it switched off', async () => {
  api.previewSkill.mockResolvedValue(preview({ warnings: ['Left out tool.bin: only text files and images are kept'], replaces: 'built-in' }));
  api.saveSkill.mockResolvedValue({ name: 'new-skill' });
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  const file = new File(['zip'], 'new-skill.zip', { type: 'application/zip' });
  userEvent.upload(within(dialog).getByLabelText('Skill file'), file);

  expect(await within(dialog).findByText('Review new-skill')).toBeInTheDocument();
  expect(api.previewSkill).toHaveBeenCalledWith({ file });
  expect(api.saveSkill).not.toHaveBeenCalled(); // nothing is saved before Save
  expect(within(dialog).getByText('Left out tool.bin: only text files and images are kept')).toBeInTheDocument();
  expect(within(dialog).getByText(/replaces the built-in skill of the same name/)).toBeInTheDocument();
  expect(within(dialog).getByRole('heading', { name: 'New skill' })).toBeInTheDocument();
  expect(within(dialog).getByText('SKILL.md', { selector: 'span' })).toBeInTheDocument();

  fireEvent.click(within(dialog).getByRole('button', { name: 'Save, switched off' }));
  await waitFor(() => expect(api.saveSkill).toHaveBeenCalledWith({ file }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

test('upload: an invalid file shows the server reason and stays on the first screen', async () => {
  api.previewSkill.mockRejectedValue(Object.assign(new Error('x'), { detail: 'The archive contains a symbolic link' }));
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  userEvent.upload(within(dialog).getByLabelText('Skill file'), new File(['x'], 'bad.zip'));
  expect(await within(dialog).findByText('The archive contains a symbolic link')).toBeInTheDocument();
  expect(within(dialog).queryByRole('button', { name: 'Save, switched off' })).toBeNull();
});

test('write: fill in the fields, review, save; a name you already use cannot be saved', async () => {
  api.previewSkill.mockResolvedValue(preview({ source: 'editor', exists: true }));
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'Write' }));
  const review = within(dialog).getByRole('button', { name: 'Review' });
  expect(review).toBeDisabled();
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Name/ }), { target: { value: 'new-skill' } });
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Description/ }), { target: { value: 'A new one.' } });
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Instructions/ }), { target: { value: '# Steps' } });
  fireEvent.click(review);
  expect(await within(dialog).findByText(/You already have a skill named new-skill/)).toBeInTheDocument();
  expect(api.previewSkill).toHaveBeenCalledWith({ name: 'new-skill', description: 'A new one.', body: '# Steps' });
  expect(within(dialog).getByRole('button', { name: 'Save, switched off' })).toBeDisabled();
});

test('a load failure offers a retry', async () => {
  api.fetchSkills.mockRejectedValueOnce(new Error('boom'));
  renderPane();
  expect(await screen.findByText('boom')).toBeInTheDocument();
  api.fetchSkills.mockResolvedValue(listing());
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('deep-dive')).toBeInTheDocument();
});

test('a skill that is replaced or left out says so', async () => {
  api.fetchSkills.mockResolvedValue([
    skill({ in_prompt: false, overridden_by: 'user' }),
    skill({ name: 'deep-dive', source: 'user', origin: 'editor' }),
    skill({ name: 'big-one', source: 'user', origin: 'editor', in_prompt: false }),
  ]);
  renderPane();
  expect(await screen.findByText('Replaced by your own skill of the same name')).toBeInTheDocument();
  expect(screen.getByText('Replaces the built-in skill of the same name for you')).toBeInTheDocument();
  expect(screen.getByText(/Left out of Sparky/)).toBeInTheDocument();
});

test('your own skill has an "allow in scheduled tasks" switch', async () => {
  api.fetchSkill.mockResolvedValue(detail({ name: 'my-skill', source: 'user' }));
  api.patchSkill.mockImplementation(async () => {
    api.fetchSkills.mockResolvedValue(listing().map((s) => (s.name === 'my-skill' ? { ...s, allow_unattended: true } : s)));
    return {};
  });
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getByRole('button', { name: /^my-skill, show instructions/ }));
  const toggle = await screen.findByRole('switch', { name: 'Allow in scheduled tasks' });
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  await waitFor(() => expect(api.patchSkill).toHaveBeenCalledWith('user', 'my-skill', { allow_unattended: true }));
  await waitFor(() => expect(screen.getByRole('switch', { name: 'Allow in scheduled tasks' })).toBeChecked());
});

test('built-in skills have no scheduled-task switch', async () => {
  renderPane();
  await screen.findByText('deep-dive');
  fireEvent.click(screen.getByRole('button', { name: /^deep-dive, show instructions/ }));
  await screen.findByRole('heading', { name: 'Deep dive' });
  expect(screen.queryByRole('switch', { name: 'Allow in scheduled tasks' })).toBeNull();
});

test('a skill Sparky drafted says which chat it came from and links to it', async () => {
  api.fetchUserChats.mockResolvedValue({ chats: [{ id: 'chat-1', name: 'Release notes' }] });
  api.fetchSkills.mockResolvedValue([skill({ name: 'drafted', source: 'user', enabled: false, origin: 'sparky', source_ref: 'chat-1' })]);
  api.fetchSkill.mockResolvedValue(detail({ name: 'drafted', source: 'user' }));
  const onOpenChat = jest.fn();
  renderPane({ onOpenChat });
  expect(await screen.findByText('Drafted by Sparky in Release notes')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^drafted, show instructions/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open the chat' }));
  expect(onOpenChat).toHaveBeenCalledWith('chat-1');
});

test('a draft whose chat is gone still says it came from Sparky', async () => {
  api.fetchSkills.mockResolvedValue([skill({ name: 'drafted', source: 'user', enabled: false, origin: 'sparky', source_ref: 'gone' })]);
  renderPane();
  expect(await screen.findByText('Drafted by Sparky')).toBeInTheDocument();
});

test('from URL: fetch, read the review, save pinned to what was reviewed', async () => {
  api.previewSkill.mockResolvedValue(
    preview({ source: 'url', source_ref: `https://github.com/o/r@${'a'.repeat(40)}`, pinned_url: `https://github.com/o/r/tree/${'a'.repeat(40)}` })
  );
  api.saveSkill.mockResolvedValue({ name: 'new-skill' });
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  const fetchButton = within(dialog).getByRole('button', { name: 'Fetch and review' });
  expect(fetchButton).toBeDisabled();
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'URL' }), { target: { value: ' https://github.com/o/r ' } });
  fireEvent.click(fetchButton);
  expect(await within(dialog).findByText('Review new-skill')).toBeInTheDocument();
  expect(api.previewSkill).toHaveBeenCalledWith({ url: 'https://github.com/o/r' });
  expect(within(dialog).getByText(/Fetched from https:\/\/github.com\/o\/r@/)).toBeInTheDocument();
  expect(api.saveSkill).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save, switched off' }));
  await waitFor(() =>
    expect(api.saveSkill).toHaveBeenCalledWith({
      url: `https://github.com/o/r/tree/${'a'.repeat(40)}`,
      expect_ref: `https://github.com/o/r@${'a'.repeat(40)}`,
    })
  );
});

test('from URL: Enter in the field fetches, only with a non-empty address', async () => {
  api.previewSkill.mockResolvedValue(preview({ source: 'url', source_ref: `https://github.com/o/r@${'a'.repeat(40)}`, pinned_url: 'https://github.com/o/r' }));
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  const field = within(dialog).getByRole('textbox', { name: 'URL' });
  fireEvent.keyDown(field, { key: 'Enter' });
  expect(api.previewSkill).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: 'https://github.com/o/r' } });
  fireEvent.keyDown(field, { key: 'Enter' });
  expect(await within(dialog).findByText('Review new-skill')).toBeInTheDocument();
  expect(api.previewSkill).toHaveBeenCalledTimes(1);
  expect(api.previewSkill).toHaveBeenCalledWith({ url: 'https://github.com/o/r' });
});

test('from URL: several skills in one repository ask which one', async () => {
  api.previewSkill
    .mockRejectedValueOnce(
      Object.assign(new Error('x'), { detail: 'This contains more than one skill (skills/a, skills/b). Choose one.', data: { candidates: ['skills/a', 'skills/b'] } })
    )
    .mockResolvedValueOnce(preview({ source: 'url', source_ref: `https://e.com/x.zip@sha256:abc`, pinned_url: 'https://e.com/x.zip' }));
  api.saveSkill.mockResolvedValue({});
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'URL' }), { target: { value: 'https://e.com/x.zip' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Fetch and review' }));
  expect(await within(dialog).findByText(/more than one skill/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('radio', { name: 'skills/b' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Review this skill' }));
  await waitFor(() => expect(api.previewSkill).toHaveBeenLastCalledWith({ url: 'https://e.com/x.zip', path: 'skills/b' }));
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Save, switched off' }));
  await waitFor(() =>
    expect(api.saveSkill).toHaveBeenCalledWith({ url: 'https://e.com/x.zip', path: 'skills/b', expect_ref: 'https://e.com/x.zip@sha256:abc' })
  );
});

test('from URL: a refused address shows the reason', async () => {
  api.previewSkill.mockRejectedValue(Object.assign(new Error('x'), { detail: 'URL is not allowed: the host must be a publicly reachable http(s) address' }));
  renderPane();
  await screen.findByText('my-skill');
  fireEvent.click(screen.getAllByRole('button', { name: /Add skill/ })[0]);
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('tab', { name: 'From URL' }));
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'URL' }), { target: { value: 'https://127.0.0.1/x.zip' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Fetch and review' }));
  expect(await within(dialog).findByText(/URL is not allowed/)).toBeInTheDocument();
  expect(within(dialog).queryByRole('button', { name: 'Save, switched off' })).toBeNull();
});

describe('check for update', () => {
  const sha = (c) => c.repeat(40);
  const imported = skill({ name: 'my-skill', source: 'user', enabled: true, origin: 'url', source_ref: `https://github.com/o/r@${sha('a')}` });

  const openCheck = async () => {
    api.fetchSkills.mockResolvedValue([imported]);
    api.fetchSkill.mockResolvedValue(detail({ name: 'my-skill', source: 'user' }));
    renderPane();
    await screen.findByText('my-skill');
    expect(screen.getByText(`Imported from https://github.com/o/r (aaaaaaa)`)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^my-skill, show instructions/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Check for update' }));
    return screen.findByRole('dialog');
  };

  test('says so when you already have the latest version', async () => {
    api.previewSkill.mockResolvedValue(preview({ name: 'my-skill', source_ref: `https://github.com/o/r@${sha('a')}` }));
    const dialog = await openCheck();
    expect(await within(dialog).findByText(/You have the latest version/)).toBeInTheDocument();
    expect(api.previewSkill).toHaveBeenCalledWith({ url: 'https://github.com/o/r' });
    expect(within(dialog).queryByRole('button', { name: /Replace/ })).toBeNull();
  });

  test('shows the new version for review and replaces it, switched off', async () => {
    api.previewSkill.mockResolvedValue(
      preview({ name: 'my-skill', source_ref: `https://github.com/o/r@${sha('b')}`, pinned_url: `https://github.com/o/r/tree/${sha('b')}` })
    );
    api.updateSkill.mockResolvedValue({});
    const dialog = await openCheck();
    expect(await within(dialog).findByText(/A different version is available \(bbbbbbb\)/)).toBeInTheDocument();
    expect(within(dialog).getByRole('heading', { name: 'New skill' })).toBeInTheDocument();
    expect(api.updateSkill).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Replace, switched off' }));
    await waitFor(() =>
      expect(api.updateSkill).toHaveBeenCalledWith('my-skill', {
        url: `https://github.com/o/r/tree/${sha('b')}`,
        expect_ref: `https://github.com/o/r@${sha('b')}`,
      })
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  test('refuses to replace when the address now serves another skill', async () => {
    api.previewSkill.mockResolvedValue(preview({ name: 'other', source_ref: `https://github.com/o/r@${sha('b')}` }));
    const dialog = await openCheck();
    expect(await within(dialog).findByText(/now serves a skill named other/)).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /Replace/ })).toBeNull();
  });

  test('a failed check shows the reason', async () => {
    api.previewSkill.mockRejectedValue(Object.assign(new Error('x'), { detail: 'GitHub could not find that repository or branch' }));
    const dialog = await openCheck();
    expect(await within(dialog).findByText(/could not find that repository/)).toBeInTheDocument();
  });
});
