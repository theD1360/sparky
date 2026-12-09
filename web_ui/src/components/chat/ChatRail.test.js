import React from 'react';
import { act, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import ChatRail from './ChatRail';
import ChatHeader from './ChatHeader';
import { deriveRail } from '../../utils/chatRail';
import { readRailOpen, useRailOpen, writeRailOpen } from '../../utils/chatRailState';

const call = (name, args, callId, extra = {}) => ({ role: 'tool', toolName: name, args, result: 'ok', status: 'success', callId, ...extra });

const messages = [
  { role: 'user', text: 'go', attachments: [{ file_id: 'f1', name: 'brief.pdf' }] },
  call('write_todos', { todos: [{ content: 'Plan it', status: 'completed' }, { content: 'Build it', status: 'in_progress' }, { content: 'Ship it', status: 'pending' }] }, 'w1'),
  call('task', { description: 'Look <b>things</b> up', subagent_type: 'researcher' }, 't1'),
  call('fetch', {}, 'c1', { parentCallId: 't1', agent: 'researcher' }),
  call('read_file', { file_path: '/very/long/path/to/some/file.txt' }, 'r1'),
  call('write_file', { file_path: '/out.md', content: 'x' }, 'w2'),
  call('note_finding', { title: 'The cache is stale', finding: 'f', evidence: 'e' }, 'n1'),
  { role: 'approval', approvalId: 'p1', state: 'pending', actions: [{ name: 'execute', args: { command: 'ls' } }] },
];

const renderRail = (msgs = messages, props = {}) => {
  const onReveal = jest.fn();
  render(<ChatRail rail={deriveRail(msgs)} onReveal={onReveal} {...props} />);
  return { onReveal };
};

describe('ChatRail', () => {
  test('shows every section from the transcript', () => {
    renderRail();
    expect(screen.getByRole('complementary', { name: 'Chat details' })).toBeInTheDocument();
    const progress = screen.getByRole('region', { name: 'Progress' });
    expect(within(progress).getByText('Plan it')).toBeInTheDocument();
    expect(within(progress).getByTitle('Completed')).toBeInTheDocument();
    expect(within(progress).getByLabelText('In progress')).toBeInTheDocument();
    expect(within(progress).getByTitle('Pending')).toBeInTheDocument();
    const agents = screen.getByRole('region', { name: 'Sub-agents' });
    expect(within(agents).getByText('Researcher')).toBeInTheDocument();
    expect(within(agents).getByText('1 step')).toBeInTheDocument();
    const files = screen.getByRole('region', { name: 'Files' });
    expect(within(files).getByText('/out.md')).toBeInTheDocument();
    expect(within(files).getByText('Written')).toBeInTheDocument();
    expect(within(files).getByText('Read')).toBeInTheDocument();
    expect(within(files).getByText('brief.pdf')).toBeInTheDocument();
    const attention = screen.getByRole('region', { name: 'Findings and approvals' });
    expect(within(attention).getByText('The cache is stale')).toBeInTheDocument();
    expect(within(attention).getByText('Shell command')).toBeInTheDocument();
  });

  test('long paths and descriptions carry the full text in a title; markup stays text', () => {
    renderRail();
    expect(screen.getByTitle('/very/long/path/to/some/file.txt')).toBeInTheDocument();
    expect(screen.getByTitle('Researcher: Look <b>things</b> up')).toBeInTheDocument();
    expect(screen.getByText('Look <b>things</b> up')).toBeInTheDocument();
    // eslint-disable-next-line testing-library/no-node-access
    expect(document.querySelector('b')).toBeNull();
  });

  test('every section has a quiet empty line when there is nothing', () => {
    renderRail([]);
    expect(screen.getByText('No plan yet')).toBeInTheDocument();
    expect(screen.getAllByRole('region')).toHaveLength(4);
    expect(screen.getByText('No files yet')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  test('clicking a row asks the chat to reveal its target; there are no approve or deny buttons', async () => {
    const { onReveal } = renderRail();
    await userEvent.click(screen.getByRole('button', { name: /Researcher/ }));
    expect(onReveal).toHaveBeenLastCalledWith('subagent-t1');
    await userEvent.click(screen.getByRole('button', { name: /\/out\.md/ }));
    expect(onReveal).toHaveBeenLastCalledWith('step-w2');
    await userEvent.click(screen.getByRole('button', { name: /The cache is stale/ }));
    expect(onReveal).toHaveBeenLastCalledWith('step-n1');
    await userEvent.click(screen.getByRole('button', { name: /Shell command/ }));
    expect(onReveal).toHaveBeenLastCalledWith('approval-p1');
    expect(screen.queryByRole('button', { name: /approve|deny|allow|reject/i })).not.toBeInTheDocument();
  });

  test('a row without a target (no call id) is plain text, not a button', () => {
    renderRail([call('read_file', { file_path: '/old.txt' }, undefined)]);
    expect(screen.getByText('/old.txt')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  test('the close button appears when an onClose is given (mobile drawer)', async () => {
    const onClose = jest.fn();
    renderRail([], { onClose });
    await userEvent.click(screen.getByRole('button', { name: 'Close details' }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe('rail open state', () => {
  beforeEach(() => window.localStorage.clear());

  test('defaults to the screen width default and remembers the toggle', () => {
    const { result, unmount } = renderHook(({ wide }) => useRailOpen(wide), { initialProps: { wide: true } });
    expect(result.current[0]).toBe(true);
    act(() => result.current[1]());
    expect(result.current[0]).toBe(false);
    expect(readRailOpen()).toBe(false);
    unmount();
    // A new page load: the saved choice wins over the screen default.
    const { result: reloadedResult } = renderHook(() => useRailOpen(true));
    expect(reloadedResult.current[0]).toBe(false);
  });

  test('closed by default on a narrow screen, and open once the user opens it', () => {
    const { result } = renderHook(() => useRailOpen(false));
    expect(result.current[0]).toBe(false);
    act(() => result.current[1]());
    expect(result.current[0]).toBe(true);
    expect(window.localStorage.getItem('sparky_chat_rail_open')).toBe('open');
  });

  test('works when storage is unavailable', () => {
    const spy = jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const set = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    try {
      expect(readRailOpen()).toBeNull();
      expect(() => writeRailOpen(true)).not.toThrow();
      const { result } = renderHook(() => useRailOpen(true));
      act(() => result.current[1]());
      expect(result.current[0]).toBe(false);
    } finally {
      spy.mockRestore();
      set.mockRestore();
    }
  });
});

describe('a plan the chat is running', () => {
  const plan = { id: 'p-1', title: 'Move the blog', status: 'in_progress', steps: [{ id: 's1', text: 'Create the repo', status: 'in_progress' }, { id: 's2', text: 'Deploy', status: 'pending' }] };
  const renderWithPlan = (rail) =>
    render(
      <MemoryRouter>
        <ChatRail rail={rail} onReveal={() => {}} />
      </MemoryRouter>
    );

  test('Progress shows the plan title as a link to the viewer above the todo list', () => {
    renderWithPlan({ ...deriveRail(messages), plan });
    const progress = screen.getByRole('region', { name: 'Progress' });
    const link = within(progress).getByRole('link', { name: 'Move the blog' });
    expect(link).toHaveAttribute('href', '/documents/p-1');
    expect(within(progress).getByText('In progress')).toBeInTheDocument();
    expect(within(progress).getByText('Create the repo')).toBeInTheDocument();
    expect(within(progress).getByText('Build it')).toBeInTheDocument(); // an extra todo that is not a plan step
  });

  test('the plan steps show without any write_todos call, and extra todos are added once without duplicates', () => {
    renderWithPlan({ ...deriveRail([{ role: 'user', text: 'go' }]), plan });
    const progress = screen.getByRole('region', { name: 'Progress' });
    expect(within(progress).getByText('Create the repo')).toBeInTheDocument();
    expect(within(progress).getByText('Deploy')).toBeInTheDocument();
    expect(within(progress).queryByText('No plan yet')).toBeNull();
  });

  test('plan steps come first, extra todos below, and a todo with a step text or id is not repeated', () => {
    const msgs = [
      call('write_todos', { todos: [
        { content: 'Deploy', status: 'completed' },
        { content: '  create   the REPO ', status: 'pending' },
        { content: '[s2] Deploy now', status: 'pending' },
        { content: 'Check the logs', status: 'in_progress' },
      ] }, 'w1'),
    ];
    renderWithPlan({ ...deriveRail(msgs), plan });
    const items = within(screen.getByRole('region', { name: 'Progress' })).getAllByRole('listitem').map((li) => li.textContent);
    expect(items).toEqual(['Move the blogIn progress', 'Create the repo', 'PendingDeploy', 'Check the logs']);
  });

  test('only the latest in-progress step is current, a skipped step counts as done', () => {
    const many = { ...plan, steps: [
      { id: 's1', text: 'One', status: 'in_progress' },
      { id: 's2', text: 'Two', status: 'in_progress' },
      { id: 's3', text: 'Three', status: 'skipped' },
    ] };
    renderWithPlan({ ...deriveRail([]), plan: many });
    const progress = screen.getByRole('region', { name: 'Progress' });
    expect(within(progress).getAllByLabelText('In progress')).toHaveLength(1);
    expect(within(progress).getByTitle('Completed')).toBeInTheDocument();
  });

  test('without a plan nothing is linked', () => {
    renderWithPlan({ ...deriveRail(messages), plan: null });
    expect(within(screen.getByRole('region', { name: 'Progress' })).queryByRole('link')).toBeNull();
  });
});

describe('header toggle', () => {
  const header = (rail) => (
    <ChatHeader title="t" tokenUsage={{ total_tokens: 0, input_tokens: 0, output_tokens: 0 }} estimatedTokens={0} maxTokens={1000} rail={rail} onOpenHelp={() => {}} />
  );

  test('is a labelled button with aria-expanded that calls onToggle', () => {
    const onToggle = jest.fn();
    const { rerender } = render(header({ open: false, onToggle, controls: 'chat-rail' }));
    const button = screen.getByRole('button', { name: 'Show details' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(button).toHaveAttribute('aria-controls', 'chat-rail');
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledTimes(1);
    rerender(header({ open: true, onToggle, controls: 'chat-rail' }));
    expect(screen.getByRole('button', { name: 'Hide details' })).toHaveAttribute('aria-expanded', 'true');
  });

  test('is absent outside a chat', () => {
    render(header(null));
    expect(screen.queryByRole('button', { name: /details/i })).not.toBeInTheDocument();
  });
});
