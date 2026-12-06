import React from 'react';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SubAgentCard from './SubAgentCard';
import { nestSubAgents } from './nestSubAgents';
import { formatElapsed, friendlyAgentName } from './subAgentInfo';

jest.mock('./Markdown', () => ({ __esModule: true, default: ({ children }) => <div data-testid="markdown">{children}</div> }));

const taskArgs = { description: 'Research the thing\nin depth', subagent_type: 'researcher' };
const use = (name, callId, args = {}, extra = {}) => ({ role: 'tool_use', toolName: name, toolData: { name, args }, args, callId, ...extra });
const done = (name, callId, args = {}, extra = {}) => ({ role: 'tool', toolName: name, args, result: 'ok', status: 'success', toolData: { result: {} }, callId, ...extra });

const entryOf = (messages) => nestSubAgents(messages)[0];
const child = (msg) => ({ ...msg, parentCallId: 't1', agent: 'researcher' });

const render1 = (messages, props = {}) =>
  render(<SubAgentCard entry={entryOf(messages)} active={false} {...props} />);

describe('SubAgentCard', () => {
  test('collapsed by default: name, one-line brief and step count; nothing nested shown', () => {
    render1([
      done('task', 't1', taskArgs, { result: 'Final report', startedAt: 1000, endedAt: 8000 }),
      child(done('fetch', 'c1', { url: 'http://x' })),
      child(done('fetch', 'c2', { url: 'http://y' })),
    ]);
    const header = screen.getByRole('button', { name: /Researcher/ });
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(header).toHaveTextContent('2 steps · 7s');
    expect(header).toHaveTextContent('Research the thing in depth'); // whitespace collapsed to one line
    expect(screen.queryByText('Final report')).not.toBeInTheDocument();
    expect(screen.queryByText('Parameters')).not.toBeInTheDocument();
  });

  test('has a stable DOM id for the rail to scroll to', () => {
    render1([done('task', 't1', taskArgs)]);
    // eslint-disable-next-line testing-library/no-node-access
    expect(document.getElementById('subagent-t1')).toBeInTheDocument();
  });

  test('expanded: the full brief, the steps, the thoughts and the report as markdown', async () => {
    render1([
      done('task', 't1', taskArgs, { result: '## Final report' }),
      child(use('fetch', 'c1', { url: 'http://x' })),
      { role: 'thought', text: 'thinking out loud', parentCallId: 't1', agent: 'researcher' },
      child(done('read_file', 'c2', { file_path: '/a.txt' })),
    ]);
    await userEvent.click(screen.getByRole('button', { name: /Researcher/ }));
    expect(screen.getByRole('button', { name: /Researcher/ })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('Task')).toBeInTheDocument();
    expect(screen.getAllByText(/Research the thing/)).toHaveLength(2); // header line and the full brief
    expect(screen.getByText('Steps')).toBeInTheDocument();
    expect(screen.getByText('http://x')).toBeInTheDocument(); // a nested ToolMessage summary
    expect(screen.getByText('/a.txt')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Thought/ })).toBeInTheDocument();
    expect(screen.getByTestId('markdown')).toHaveTextContent('## Final report');
    // eslint-disable-next-line testing-library/no-node-access
    expect(document.getElementById('step-c2')).toBeInTheDocument();
  });

  test('running: spinner and the label of the step in progress, still collapsed', () => {
    render1(
      [use('task', 't1', taskArgs, { startedAt: Date.now() }), child(done('read_file', 'c1')), child(use('fetch', 'c2', { url: 'u' }))],
      { active: true }
    );
    const header = screen.getByRole('button', { name: /Researcher/ });
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(header).toHaveTextContent('Running Fetch a web page…');
    expect(screen.getByLabelText('Running')).toBeInTheDocument();
  });

  test('running with no step yet says it is working', () => {
    render1([use('task', 't1', taskArgs)], { active: true });
    expect(screen.getByRole('button', { name: /Researcher/ })).toHaveTextContent('Working…');
  });

  test('failed: failed indicator and the error text as the report', async () => {
    render1([done('task', 't1', taskArgs, { status: 'error', result: 'boom' }), child(done('fetch', 'c1'))]);
    const header = screen.getByRole('button', { name: /Researcher/ });
    expect(header).toHaveTextContent('Failed, 1 step');
    expect(screen.getByTitle('Failed')).toBeInTheDocument();
    await userEvent.click(header);
    expect(screen.getByText('Error')).toBeInTheDocument();
    expect(screen.getByTestId('markdown')).toHaveTextContent('boom');
  });

  test('an unanswered call after the turn ended shows as stopped, not running', () => {
    render1([use('task', 't1', taskArgs), child(done('fetch', 'c1'))], { active: false });
    expect(screen.getByRole('button', { name: /Researcher/ })).toHaveTextContent('Stopped, 1 step');
    expect(screen.queryByLabelText('Running')).not.toBeInTheDocument();
  });

  test('names the agent from the task args when it has not done anything yet, and falls back to the agent field', () => {
    render1([use('task', 't1', { description: 'x', subagent_type: 'general-purpose' })], { active: true });
    expect(screen.getByRole('button', { name: /General-purpose/ })).toBeInTheDocument();
  });

  test('a reveal request for a step inside the card opens it', () => {
    const entry = entryOf([done('task', 't1', taskArgs), child(done('fetch', 'c1', { url: 'http://x' }))]);
    const { rerender } = render(<SubAgentCard entry={entry} active={false} revealRequest={null} />);
    expect(screen.queryByText('http://x')).not.toBeInTheDocument();
    rerender(<SubAgentCard entry={entry} active={false} revealRequest={{ id: 'step-c1', nonce: 1 }} />);
    expect(screen.getByText('http://x')).toBeInTheDocument();
  });

  test('renders text as text, never as markup', async () => {
    render1([done('task', 't1', { description: '<img src=x onerror=alert(1)>', subagent_type: 'researcher' })]);
    // eslint-disable-next-line testing-library/no-node-access
    expect(document.querySelector('img')).toBeNull();
    expect(screen.getByRole('button', { name: /Researcher/ })).toHaveTextContent('<img src=x onerror=alert(1)>');
  });

  test('the elapsed time of a running card ticks', () => {
    jest.useFakeTimers();
    try {
      const start = Date.now();
      render1([use('task', 't1', taskArgs, { startedAt: start })], { active: true });
      expect(screen.getByRole('button', { name: /Researcher/ })).toHaveTextContent('0s');
      act(() => {
        jest.advanceTimersByTime(5000);
      });
      expect(screen.getByRole('button', { name: /Researcher/ })).toHaveTextContent('5s');
    } finally {
      jest.useRealTimers();
    }
  });
});

describe('helpers', () => {
  test('friendly agent names', () => {
    expect(friendlyAgentName('researcher')).toBe('Researcher');
    expect(friendlyAgentName('general-purpose')).toBe('General-purpose');
    expect(friendlyAgentName('deep_researcher')).toBe('Deep researcher');
    expect(friendlyAgentName(undefined)).toBe('Sub-agent');
  });

  test('elapsed time format', () => {
    expect(formatElapsed(0)).toBe('0s');
    expect(formatElapsed(7400)).toBe('7s');
    expect(formatElapsed(65000)).toBe('1m 05s');
    expect(formatElapsed(3723000)).toBe('1h 02m');
    expect(formatElapsed(-5)).toBe('');
    expect(formatElapsed(NaN)).toBe('');
  });
});
