export const TOOL_ROLES = new Set(['tool_use', 'tool', 'tool_result']);

const sameMembers = (a, b) => a.length === b.length && a.every((m, i) => m === b[i]);

/**
 * Group consecutive tool messages into one entry; everything else stays as is.
 * A `subagent` entry (see nestSubAgents) becomes an item of its own type.
 * Pass the previous result as `previous` to keep entries referentially stable when their
 * members did not change (so memoised ToolGroup / ChatMessage children skip re-rendering).
 */
export function groupMessages(messages, previous = []) {
  const prevByKey = new Map(previous.map((item) => [item.key, item]));
  const items = [];
  let openGroup = null; // { key, members } being collected
  const closeGroup = () => {
    if (!openGroup) return;
    const prev = prevByKey.get(openGroup.key);
    items.push(
      prev && prev.type === 'tools' && sameMembers(prev.messages, openGroup.members)
        ? prev
        : { type: 'tools', key: openGroup.key, messages: openGroup.members }
    );
    openGroup = null;
  };
  messages.forEach((message, index) => {
    if (TOOL_ROLES.has(message.role)) {
      if (!openGroup) openGroup = { key: `tools-${index}`, members: [] };
      openGroup.members.push(message);
    } else {
      closeGroup();
      const key =
        message.role === 'approval' && message.approvalId
          ? `approval-${message.approvalId}`
          : message.role === 'subagent'
            ? `subagent-${message.callId}`
            : `msg-${index}`;
      const prev = prevByKey.get(key);
      const type = message.role === 'subagent' ? 'subagent' : 'message';
      items.push(prev && prev.type === type && prev.message === message ? prev : { type, key, message });
    }
  });
  closeGroup();
  return items;
}
