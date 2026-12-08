import { deriveRail, MAX_RAIL_FILES } from './chatRail';
import { nestSubAgents } from '../components/chat/nestSubAgents';

const call = (name, args, callId, extra = {}) => ({ role: 'tool', toolName: name, args, result: 'ok', status: 'success', callId, ...extra });
const running = (name, args, callId, extra = {}) => ({ role: 'tool_use', toolName: name, toolData: { name, args }, args, callId, ...extra });

describe('deriveRail: progress', () => {
  test('is the latest write_todos list of the top-level agent', () => {
    const rail = deriveRail([
      call('write_todos', { todos: [{ content: 'old', status: 'pending' }] }, 'w1'),
      call('write_todos', { todos: [{ content: 'A', status: 'completed' }, { content: 'B', status: 'in_progress' }, { content: 'C', status: 'pending' }] }, 'w2'),
      call('write_todos', { todos: [{ content: 'sub plan', status: 'pending' }] }, 'w3', { parentCallId: 't1' }),
    ]);
    expect(rail.progress).toEqual([
      { content: 'A', status: 'completed' },
      { content: 'B', status: 'in_progress' },
      { content: 'C', status: 'pending' },
    ]);
  });

  test('is null without a plan, and an unknown status counts as pending', () => {
    expect(deriveRail([]).progress).toBeNull();
    expect(deriveRail([call('write_todos', { todos: [{ content: 'x', status: 'weird' }] }, 'w')]).progress).toEqual([{ content: 'x', status: 'pending' }]);
    expect(deriveRail([call('write_todos', { todos: 'nope' }, 'w')]).progress).toBeNull();
  });
});

describe('deriveRail: planSignature', () => {
  const note = (step, status, id, extra) => call('note_plan_step', { step, note: 'n', status }, id, extra);

  test('is empty without plan calls and changes with each finished note_plan_step or write_todos', () => {
    expect(deriveRail([]).planSignature).toBe('');
    const a = [note('s1', 'in_progress', 'n1')];
    const b = [...a, note('s1', 'completed', 'n2')];
    const c = [...b, call('write_todos', { todos: [] }, 'w1')];
    const sigs = [a, b, c].map((m) => deriveRail(m).planSignature);
    expect(new Set(sigs).size).toBe(3);
    expect(deriveRail(a).planSignature).toBe(deriveRail([note('s1', 'in_progress', 'x9')]).planSignature);
  });

  test('ignores a running call and sub-agent calls', () => {
    expect(deriveRail([running('note_plan_step', { step: 's1' }, 'n1')]).planSignature).toBe('');
    expect(deriveRail([note('s1', 'completed', 'n1', { parentCallId: 't1' })]).planSignature).toBe('');
  });
});

describe('deriveRail: sub-agents', () => {
  const task = (id, description, extra = {}) => call('task', { description, subagent_type: 'researcher' }, id, extra);

  test('one row per task call with name, description, status and step count', () => {
    const rail = deriveRail([
      task('t1', 'Find things'),
      call('fetch', {}, 'c1', { parentCallId: 't1', agent: 'researcher' }),
      call('fetch', {}, 'c2', { parentCallId: 't1', agent: 'researcher' }),
      call('task', { description: 'Break it', subagent_type: 'general-purpose' }, 't2', { status: 'error' }),
      running('task', { description: 'Still going', subagent_type: 'general-purpose' }, 't3'),
    ], { active: true });
    expect(rail.subagents).toEqual([
      { callId: 't1', name: 'Researcher', description: 'Find things', status: 'done', steps: 2, targetId: 'subagent-t1' },
      { callId: 't2', name: 'General-purpose', description: 'Break it', status: 'failed', steps: 0, targetId: 'subagent-t2' },
      { callId: 't3', name: 'General-purpose', description: 'Still going', status: 'running', steps: 0, targetId: 'subagent-t3' },
    ]);
  });

  test('an unanswered task call is stopped once the turn is over', () => {
    const rail = deriveRail([running('task', { description: 'x' }, 't1')], { active: false });
    expect(rail.subagents[0].status).toBe('stopped');
  });
});

describe('deriveRail: files', () => {
  test('de-duplicates, most recent first, with a read or written marker and a target step', () => {
    const rail = deriveRail([
      call('read_file', { file_path: '/a.txt' }, 'r1'),
      call('write_file', { file_path: '/b.txt', content: 'x' }, 'w1'),
      call('read_file', { file_path: '/b.txt' }, 'r2'),
      call('edit_file', { file_path: '/c.txt' }, 'e1'),
      call('read_file', { file_path: '/a.txt' }, 'r3'),
      call('delete', { file_path: '/d.txt' }, 'd1'),
      call('ls', { path: '/' }, 'l1'),
    ]);
    expect(rail.files).toEqual([
      { path: '/d.txt', kind: 'deleted', targetId: 'step-d1' },
      { path: '/a.txt', kind: 'read', targetId: 'step-r3' },
      { path: '/c.txt', kind: 'written', targetId: 'step-e1' },
      { path: '/b.txt', kind: 'written', targetId: 'step-r2' },
    ]);
  });

  test('caps the list and has no target for a call without an id', () => {
    const many = Array.from({ length: MAX_RAIL_FILES + 5 }, (_, i) => call('read_file', { file_path: `/f${i}` }, undefined));
    const rail = deriveRail(many);
    expect(rail.files).toHaveLength(MAX_RAIL_FILES);
    expect(rail.files[0]).toEqual({ path: `/f${MAX_RAIL_FILES + 4}`, kind: 'read', targetId: null });
  });

  test('includes steps inside a sub-agent and lists attachments once', () => {
    const rail = deriveRail([
      { role: 'user', text: 'see', attachments: [{ file_id: 'f1', name: 'notes.pdf' }] },
      { role: 'user', text: 'again', attachments: [{ file_id: 'f1', name: 'notes.pdf' }, { name: 'b.png' }] },
      call('read_file', { file_path: '/in.txt' }, 'r1', { parentCallId: 't1', agent: 'researcher' }),
    ]);
    expect(rail.files.map((f) => f.path)).toEqual(['/in.txt']);
    expect(rail.attachments).toEqual([{ name: 'notes.pdf', fileId: 'f1' }, { name: 'b.png', fileId: null }]);
  });
});

describe('deriveRail: findings and approvals', () => {
  test('lists note_finding titles only, linked to the step', () => {
    const rail = deriveRail([
      call('note_finding', { title: ' Cache is stale ', finding: 'long text', evidence: 'more' }, 'n1'),
      call('note_finding', { finding: 'no title' }, 'n2'),
    ]);
    expect(rail.findings).toEqual([{ title: 'Cache is stale', targetId: 'step-n1' }]);
  });

  test('lists pending approvals only, without showing a command', () => {
    const rail = deriveRail([
      { role: 'approval', approvalId: 'p1', state: 'pending', actions: [{ name: 'execute', args: { command: 'rm -rf /' } }] },
      { role: 'approval', approvalId: 'p2', state: 'pending', actions: [{ name: 'write_file', args: { file_path: '/x.py' } }, { name: 'delete', args: { file_path: '/y' } }] },
      { role: 'approval', approvalId: 'p3', state: 'approved', actions: [{ name: 'execute', args: { command: 'ls' } }] },
    ]);
    expect(rail.approvals).toEqual([
      { approvalId: 'p1', label: 'Shell command', targetId: 'approval-p1' },
      { approvalId: 'p2', label: 'File change: /x.py (+1)', targetId: 'approval-p2' },
    ]);
    expect(JSON.stringify(rail.approvals)).not.toContain('rm -rf');
  });

  test('a document deletion is labelled, never "undefined"', () => {
    const rail = deriveRail([
      { role: 'approval', approvalId: 'd1', state: 'pending', actions: [{ name: 'delete_document', args: { document: 'notes.md', reason: 'old' } }] },
    ]);
    expect(rail.approvals).toHaveLength(1);
    expect(rail.approvals[0].label).toMatch(/^Delete document/);
    expect(rail.approvals[0].label).not.toContain('undefined');
  });

  test('an empty or missing transcript gives empty sections', () => {
    expect(deriveRail(undefined)).toEqual({ progress: null, planSignature: '', subagents: [], files: [], attachments: [], findings: [], approvals: [] });
  });
});

describe('deriveRail: shared nesting', () => {
  test('uses the nested transcript it is given and gives the same rows as computing it itself', () => {
    const messages = [
      call('task', { description: 'Find', subagent_type: 'researcher' }, 't1'),
      call('fetch', {}, 'c1', { parentCallId: 't1', agent: 'researcher' }),
    ];
    const nested = nestSubAgents(messages);
    expect(deriveRail(messages, { nested }).subagents).toEqual(deriveRail(messages).subagents);
    const marked = [{ ...nested[0], task: { ...nested[0].task, toolData: { name: 'task', args: { description: 'From nested', subagent_type: 'researcher' } }, args: { description: 'From nested', subagent_type: 'researcher' } } }];
    expect(deriveRail(messages, { nested: marked }).subagents[0].description).toBe('From nested');
  });
});
