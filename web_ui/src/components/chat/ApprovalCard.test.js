import React from 'react';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ApprovalCard from './ApprovalCard';
import {
  applyApprovalResolved,
  approvalEntryFromFrame,
  commandOf,
  decisionsFor,
  extraArgsOf,
  resumesTurn,
  revealHidden,
  upsertApproval,
  withPendingApprovals,
} from './approval';
import { groupMessages } from './groupMessages';

const LONG = `echo hi && ${'x'.repeat(500)}`;
const action = (command) => ({ name: 'execute', args: { command }, description: 'Run' });

const renderCard = (props = {}) => {
  const onDecide = jest.fn();
  const utils = render(
    <ApprovalCard runId="r1" approvalId="a1" actions={[action(LONG)]} state="pending" onDecide={onDecide} {...props} />
  );
  return { onDecide, ...utils };
};

describe('ApprovalCard', () => {
  test('shows the title and the full command, never truncated', () => {
    renderCard();
    expect(screen.getByText('Sparky wants to run a command')).toBeInTheDocument();
    expect(screen.getByTestId('approval-command').textContent).toBe(LONG);
  });

  test('moves focus to the card when it appears', () => {
    renderCard();
    expect(screen.getByRole('group')).toHaveFocus();
  });

  test('approve and deny send one decision per action', async () => {
    const { onDecide, unmount } = renderCard({ actions: [action('ls'), action('pwd')] });
    expect(screen.getByText('Sparky wants to run 2 commands')).toBeInTheDocument();
    expect(screen.getAllByTestId('approval-command').map((n) => n.textContent)).toEqual(['ls', 'pwd']);
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(onDecide).toHaveBeenCalledWith('r1', 'a1', [{ type: 'approve' }, { type: 'approve' }]);
    // Sent: both buttons are locked until the server answers.
    expect(screen.getByRole('button', { name: 'Deny' })).toBeDisabled();
    unmount();

    const { onDecide: onDeny } = renderCard();
    await userEvent.click(screen.getByRole('button', { name: 'Deny' }));
    expect(onDeny).toHaveBeenCalledWith('r1', 'a1', [{ type: 'reject' }]);
  });

  test('buttons are reachable by keyboard', async () => {
    const { onDecide } = renderCard();
    await userEvent.tab();
    expect(screen.getByRole('button', { name: 'Approve' })).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(onDecide).toHaveBeenCalledTimes(1);
  });

  test.each([
    ['approved', 'Approved'],
    ['denied', 'Denied'],
    ['expired', 'Expired'],
  ])('%s is read-only', (state, label) => {
    renderCard({ state });
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Deny' })).not.toBeInTheDocument();
    expect(screen.getByTestId('approval-command').textContent).toBe(LONG);
  });

  test('an overdue request shows as expired without waiting for the server', () => {
    renderCard({ expiresAt: new Date(Date.now() - 1000).toISOString() });
    expect(screen.getByText('Expired')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  test('expires on its own when the time passes', () => {
    jest.useFakeTimers();
    renderCard({ expiresAt: new Date(Date.now() + 5000).toISOString() });
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    act(() => jest.advanceTimersByTime(6000));
    expect(screen.getByText('Expired')).toBeInTheDocument();
    jest.useRealTimers();
  });
});

describe('ApprovalCard hidden characters and arguments', () => {
  test('shows a warning and visible escapes for hidden characters', () => {
    renderCard({ actions: [action('echo safe\u202E; rm -rf x\u200B')] });
    expect(screen.getByText('Contains hidden characters')).toBeInTheDocument();
    expect(screen.getByTestId('approval-command').textContent).toBe('echo safe\\u{202E}; rm -rf x\\u{200B}');
  });

  test('no warning for an ordinary command', () => {
    renderCard({ actions: [action('echo ok\n\tdone')] });
    expect(screen.queryByText('Contains hidden characters')).not.toBeInTheDocument();
  });

  test('shows the other arguments such as timeout beneath the command', () => {
    renderCard({ actions: [{ name: 'execute', args: { command: 'sleep 1', timeout: 600 }, description: 'Run' }] });
    expect(screen.getByTestId('approval-command').textContent).toBe('sleep 1');
    expect(screen.getByTestId('approval-args').textContent).toBe('timeout: 600');
  });
});

describe('approval frames', () => {
  const frame = (over = {}) => ({
    type: 'approval_request',
    chat_id: 'c1',
    data: { run_id: 'r1', approval_id: 'a1', actions: [action('ls')], expires_at: '2030-01-01T00:00:00Z' },
    ...over,
  });

  test('a request frame becomes a pending transcript entry for the open chat only', () => {
    expect(approvalEntryFromFrame(frame(), 'c1')).toEqual({
      role: 'approval',
      approvalId: 'a1',
      runId: 'r1',
      chatId: 'c1',
      actions: [action('ls')],
      expiresAt: '2030-01-01T00:00:00Z',
      state: 'pending',
    });
    expect(approvalEntryFromFrame(frame(), 'c2')).toBeNull();
    expect(approvalEntryFromFrame(frame(), null)).toBeNull();
    expect(approvalEntryFromFrame(frame({ data: { run_id: 'r1', approval_id: 'a1', actions: [] } }), 'c1')).toBeNull();
    expect(approvalEntryFromFrame(frame({ data: { run_id: 'r1', actions: [action('ls')] } }), 'c1')).toBeNull();
  });

  test('a replayed request does not duplicate or reopen the card', () => {
    const entry = approvalEntryFromFrame(frame(), 'c1');
    const once = upsertApproval([{ role: 'user', text: 'hi' }], entry);
    expect(upsertApproval(once, entry)).toHaveLength(2);
    const decided = applyApprovalResolved(once, { data: { run_id: 'r1', approval_id: 'a1', resolution: 'approved' } });
    expect(upsertApproval(decided, entry)[1].state).toBe('approved');
  });

  test('a resolved frame closes the card; other runs are untouched', () => {
    const entry = approvalEntryFromFrame(frame(), 'c1');
    const list = [entry];
    expect(applyApprovalResolved(list, { data: { run_id: 'r1', approval_id: 'a1', resolution: 'denied' } })[0].state).toBe('denied');
    expect(applyApprovalResolved(list, { data: { run_id: 'r1', approval_id: 'a1', resolution: 'expired' } })[0].state).toBe('expired');
    expect(applyApprovalResolved(list, { data: { run_id: 'r1', approval_id: 'a1', resolution: 'superseded' } })[0].state).toBe('superseded');
    expect(applyApprovalResolved(list, { data: { run_id: 'r1', approval_id: 'other', resolution: 'approved' } })).toBe(list);
  });

  test('only approve and deny resume the typing state', () => {
    expect(resumesTurn('approved')).toBe(true);
    expect(resumesTurn('denied')).toBe(true);
    expect(resumesTurn('expired')).toBe(false);
    expect(resumesTurn('superseded')).toBe(false);
  });

  test('hidden control and format characters are shown as escapes', () => {
    const evil = 'ls\u202Eevil\u200B\r\u2066x\u2069\u0007\n\tdone';
    const { text, hidden } = revealHidden(evil);
    expect(hidden).toBe(true);
    expect(text).toBe('ls\\u{202E}evil\\u{200B}\\u{D}\\u{2066}x\\u{2069}\\u{7}\n\tdone');
    expect(revealHidden('echo "héllo"\n\tok')).toEqual({ text: 'echo "héllo"\n\tok', hidden: false });
    for (let cp = 0x202a; cp <= 0x202e; cp += 1) expect(revealHidden(String.fromCodePoint(cp)).hidden).toBe(true);
  });

  test('other tool arguments are listed beneath the command', () => {
    expect(extraArgsOf({ args: { command: 'ls', timeout: 30 } })).toBe('timeout: 30');
    expect(extraArgsOf({ args: { command: 'ls' } })).toBe('');
    expect(extraArgsOf({ args: { a: 1 } })).toBe('');
  });

  test('helpers', () => {
    expect(decisionsFor([1, 2], 'approve')).toEqual([{ type: 'approve' }, { type: 'approve' }]);
    expect(commandOf(action('ls -la'))).toBe('ls -la');
    expect(commandOf({ name: 'x', args: { a: 1 } })).toBe('{\n  "a": 1\n}');
  });

  test('a second pause of the same run is its own card and is decided on its own', () => {
    const first = approvalEntryFromFrame(frame(), 'c1');
    const second = approvalEntryFromFrame(
      frame({ data: { run_id: 'r1', approval_id: 'a2', actions: [action('pwd')], expires_at: '2030-01-01T00:00:00Z' } }),
      'c1'
    );
    // the resumed turn reuses the run id: the first card was decided, the second must still appear
    const decided = applyApprovalResolved([first], { data: { run_id: 'r1', approval_id: 'a1', resolution: 'approved' } });
    const both = upsertApproval(decided, second);
    expect(both.map((m) => [m.approvalId, m.state])).toEqual([['a1', 'approved'], ['a2', 'pending']]);
    // resolving the second leaves the first alone, and a replay of the first does not touch the second
    const closed = applyApprovalResolved(both, { data: { run_id: 'r1', approval_id: 'a2', resolution: 'denied' } });
    expect(closed.map((m) => m.state)).toEqual(['approved', 'denied']);
    expect(upsertApproval(both, first)).toHaveLength(2);
    const items = groupMessages(both);
    expect(items.map((i) => i.key)).toEqual(['approval-a1', 'approval-a2']);
  });

  test('history loading keeps a pending card that arrived first, without duplicates', () => {
    const card = approvalEntryFromFrame(frame(), 'c1');
    const history = [{ role: 'user', text: 'run it' }];
    const merged = withPendingApprovals(history, [card], 'c1');
    expect(merged).toEqual([...history, card]);
    expect(withPendingApprovals(merged, merged, 'c1')).toEqual(merged); // already there
    // decided cards, other chats' cards and other messages are not carried over
    const decided = { ...card, state: 'approved' };
    expect(withPendingApprovals(history, [decided], 'c1')).toBe(history);
    expect(withPendingApprovals(history, [card], 'c2')).toBe(history);
    expect(withPendingApprovals(history, [{ role: 'user', text: 'x' }], 'c1')).toBe(history);
  });

  test('an approval entry stays its own item between tool groups', () => {
    const items = groupMessages([{ role: 'tool', toolName: 'a' }, approvalEntryFromFrame(frame(), 'c1'), { role: 'tool', toolName: 'b' }]);
    expect(items.map((i) => i.type)).toEqual(['tools', 'message', 'tools']);
  });
});
