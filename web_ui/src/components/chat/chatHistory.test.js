import {
  buildMessagesFromHistory,
  pairToolResult,
  thoughtEntry,
  toolResultEntry,
  toolUseEntry,
} from './chatHistory';

const useFrame = (name, callId, extra = {}) => ({ name, args: { q: name }, ...(callId ? { call_id: callId } : {}), ...extra });
const resultFrame = (name, callId, extra = {}) => ({ name, result: `${name} result`, status: 'success', ...(callId ? { call_id: callId } : {}), ...extra });

describe('live pairing of tool results', () => {
  test('pairs by call id, so two calls of the same tool in flight do not mix up', () => {
    let messages = [toolUseEntry(useFrame('fetch', 'a')), toolUseEntry(useFrame('fetch', 'b'))];
    messages = pairToolResult(messages, toolResultEntry(resultFrame('fetch', 'a', { result: 'first' })));
    expect(messages[0]).toMatchObject({ role: 'tool', callId: 'a', result: 'first' });
    expect(messages[1].role).toBe('tool_use');
    messages = pairToolResult(messages, toolResultEntry(resultFrame('fetch', 'b', { result: 'second' })));
    expect(messages[1]).toMatchObject({ role: 'tool', callId: 'b', result: 'second' });
  });

  test('keeps the ids, the sub-agent fields and the timing on the paired entry', () => {
    const use = toolUseEntry(useFrame('fetch', 'a', { parent_call_id: 't1', agent: 'researcher' }), 1000);
    const [paired] = pairToolResult([use], toolResultEntry(resultFrame('fetch', 'a'), 4000));
    expect(paired).toMatchObject({ role: 'tool', callId: 'a', parentCallId: 't1', agent: 'researcher', startedAt: 1000, endedAt: 4000 });
  });

  test('falls back to the latest unpaired call of the same name when there are no ids', () => {
    let messages = [toolUseEntry(useFrame('fetch')), toolUseEntry(useFrame('ls'))];
    messages = pairToolResult(messages, toolResultEntry(resultFrame('fetch')));
    expect(messages.map((m) => m.role)).toEqual(['tool', 'tool_use']);
  });

  test('a result with an id falls back to the name only among calls that had no id', () => {
    const withId = toolUseEntry(useFrame('fetch', 'other'));
    const without = toolUseEntry(useFrame('fetch'));
    const messages = pairToolResult([withId, without], toolResultEntry(resultFrame('fetch', 'new')));
    expect(messages[0].role).toBe('tool_use');
    expect(messages[1].role).toBe('tool');
  });

  test('a result without a matching call stays an orphan', () => {
    const messages = pairToolResult([toolUseEntry(useFrame('ls', 'x'))], toolResultEntry(resultFrame('fetch', 'y')));
    expect(messages.map((m) => m.role)).toEqual(['tool_use', 'tool_result']);
    expect(messages[1].callId).toBe('y');
  });

  test('does not change the list it was given', () => {
    const before = [toolUseEntry(useFrame('fetch', 'a'))];
    pairToolResult(before, toolResultEntry(resultFrame('fetch', 'a')));
    expect(before[0].role).toBe('tool_use');
  });

  test('error status survives pairing', () => {
    const [paired] = pairToolResult([toolUseEntry(useFrame('fetch', 'a'))], toolResultEntry(resultFrame('fetch', 'a', { status: 'error' })));
    expect(paired.status).toBe('error');
  });

  test('a frame without ids gives an entry without id fields (old servers)', () => {
    const entry = toolUseEntry(useFrame('fetch'));
    expect('callId' in entry).toBe(false);
    expect('parentCallId' in entry).toBe(false);
  });

  test('a sub-agent thought carries the task call id; a top-level one does not', () => {
    expect(thoughtEntry({ text: 'hm', parent_call_id: 't1', agent: 'researcher' })).toEqual({ role: 'thought', text: 'hm', parentCallId: 't1', agent: 'researcher' });
    expect(thoughtEntry({ text: 'hm' })).toEqual({ role: 'thought', text: 'hm' });
  });
});

describe('history reload', () => {
  const row = (type, extra) => ({ role: 'model', message_type: type, text: type, ...extra });

  test('pairs by call id and keeps the ids, status and times', () => {
    const out = buildMessagesFromHistory([
      row('tool_use', { tool_name: 'fetch', tool_args: { u: 1 }, call_id: 'a', parent_call_id: 't1', agent: 'researcher', created_at: '2026-01-01T00:00:00Z' }),
      row('tool_use', { tool_name: 'fetch', tool_args: { u: 2 }, call_id: 'b', parent_call_id: 't1', agent: 'researcher' }),
      row('tool_result', { tool_name: 'fetch', text: 'for a', call_id: 'a', parent_call_id: 't1', agent: 'researcher', status: 'error', created_at: '2026-01-01T00:00:05Z' }),
      row('tool_result', { tool_name: 'fetch', text: 'for b', call_id: 'b', parent_call_id: 't1', agent: 'researcher', status: 'success' }),
    ]);
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({ role: 'tool', callId: 'a', parentCallId: 't1', agent: 'researcher', result: 'for a', status: 'error' });
    expect(out[0].endedAt - out[0].startedAt).toBe(5000);
    expect(out[1]).toMatchObject({ role: 'tool', callId: 'b', result: 'for b', status: 'success' });
  });

  test('rows without ids pair by tool name as before', () => {
    const out = buildMessagesFromHistory([
      row('tool_use', { tool_name: 'fetch', tool_args: {} }),
      row('tool_result', { tool_name: 'fetch', text: 'r' }),
    ]);
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ role: 'tool', toolName: 'fetch', result: 'r', status: 'success' });
    expect('callId' in out[0]).toBe(false);
  });

  test('keeps the thoughts of a sub-agent and drops top-level ones', () => {
    const out = buildMessagesFromHistory([
      row('thought', { text: 'top level' }),
      row('thought', { text: 'inside', parent_call_id: 't1', agent: 'researcher' }),
    ]);
    expect(out).toEqual([{ role: 'thought', text: 'inside', parentCallId: 't1', agent: 'researcher' }]);
  });
});
