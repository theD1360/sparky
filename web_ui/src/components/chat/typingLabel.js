export const THINKING_LABEL = 'Sparky is thinking';
export const RUNNING_TOOLS_LABEL = 'Running tools';

/**
 * Label for the typing indicator. "Running tools" only while the current turn (everything after the
 * last user message) still has an unpaired `tool_use`; a paired call becomes a `tool` message.
 */
export function typingLabel(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const { role } = messages[i];
    if (role === 'user') break;
    if (role === 'tool_use') return RUNNING_TOOLS_LABEL;
  }
  return THINKING_LABEL;
}
