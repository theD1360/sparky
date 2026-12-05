import { typingLabel, THINKING_LABEL, RUNNING_TOOLS_LABEL } from './typingLabel';

const user = { role: 'user', text: 'q' };
const use = (name) => ({ role: 'tool_use', toolData: { name } });
const done = (name) => ({ role: 'tool', toolName: name });

describe('typingLabel', () => {
  test('fresh turn with no frames is thinking', () => {
    expect(typingLabel([user])).toBe(THINKING_LABEL);
    expect(typingLabel([])).toBe(THINKING_LABEL);
  });
  test('thought only is thinking', () => {
    expect(typingLabel([user, { role: 'thought', text: 'hm' }])).toBe(THINKING_LABEL);
  });
  test('pending tool_use is running tools', () => {
    expect(typingLabel([user, use('a')])).toBe(RUNNING_TOOLS_LABEL);
  });
  test('tool_use paired with its result is thinking again', () => {
    expect(typingLabel([user, done('a')])).toBe(THINKING_LABEL);
  });
  test('two parallel tool_use with one result is still running tools', () => {
    expect(typingLabel([user, done('a'), use('b')])).toBe(RUNNING_TOOLS_LABEL);
  });
  test('tools in a previous turn do not count', () => {
    expect(typingLabel([user, use('a'), { role: 'assistant', text: 'x' }, user])).toBe(THINKING_LABEL);
    expect(typingLabel([user, done('a'), { role: 'assistant', text: 'x' }, user])).toBe(THINKING_LABEL);
  });
});
