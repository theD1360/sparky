/** The camelCase call fields of a frame / stored row: its tool call id, the enclosing `task` call and the sub-agent. */
export function callFields(data) {
  const d = data || {};
  return {
    ...(d.call_id ? { callId: d.call_id } : {}),
    ...(d.parent_call_id ? { parentCallId: d.parent_call_id } : {}),
    ...(d.agent ? { agent: d.agent } : {}),
  };
}

const toMillis = (value) => {
  const ms = typeof value === 'number' ? value : Date.parse(value);
  return Number.isFinite(ms) ? ms : undefined;
};

/** Transcript entry for a `tool_use` frame (`data` is the frame's payload). */
export function toolUseEntry(data, now = Date.now()) {
  return {
    role: 'tool_use',
    text: `${data.name}(${JSON.stringify(data.args)})`,
    toolData: data,
    timestamp: now,
    startedAt: now,
    ...callFields(data),
  };
}

/** Transcript entry for a `tool_result` frame: an orphan until `pairToolResult` finds its call. */
export function toolResultEntry(data, now = Date.now()) {
  return {
    role: 'tool_result',
    text: `${data.result}`,
    toolData: data,
    endedAt: now,
    ...callFields(data),
  };
}

/** Transcript entry for a `thought` frame. A sub-agent's thought carries its `task` call id. */
export function thoughtEntry(data) {
  return { role: 'thought', text: data.text, ...callFields({ parent_call_id: data.parent_call_id, agent: data.agent }) };
}

/** The unified `tool` entry for a call and its result. */
function mergeToolPair(use, result) {
  const resultData = result.toolData || { result: result.text, name: result.toolName };
  return {
    role: 'tool',
    toolName: result.toolName || resultData.name || use.toolName,
    args: (use.toolData && use.toolData.args) || use.args || {},
    result: result.text || '',
    status: resultData.status || result.status || 'success',
    toolData: {
      use: use.toolData || { name: use.toolName, args: use.args },
      result: {
        ...resultData,
        result_content: resultData.result_content || result.result_content,
        content_type: resultData.content_type || result.content_type,
        messages: resultData.messages || result.messages,
      },
    },
    ...(use.callId ? { callId: use.callId } : {}),
    ...(use.parentCallId ? { parentCallId: use.parentCallId } : {}),
    ...(use.agent ? { agent: use.agent } : {}),
    ...(use.startedAt !== undefined ? { startedAt: use.startedAt } : {}),
    ...(result.endedAt !== undefined ? { endedAt: result.endedAt } : {}),
  };
}

/**
 * Replace the `tool_use` that a result answers with one `tool` entry, in place. The call is found by its
 * call id; a result without one (or whose call has none) falls back to the latest unpaired call of the same
 * name. Returns false when nothing matches: the caller then keeps the result as an orphan.
 */
export function pairToolResultInPlace(list, result) {
  const name = result.toolName || (result.toolData && result.toolData.name);
  let index = -1;
  for (let i = list.length - 1; i >= 0 && index < 0; i--) {
    const m = list[i];
    if (m.role !== 'tool_use') continue;
    if (result.callId ? m.callId === result.callId : name && (m.toolData?.name || m.toolName) === name) index = i;
  }
  if (index < 0 && result.callId && name) {
    // The call came without an id (an older server): fall back to the name among those.
    for (let i = list.length - 1; i >= 0 && index < 0; i--) {
      const m = list[i];
      if (m.role === 'tool_use' && !m.callId && (m.toolData?.name || m.toolName) === name) index = i;
    }
  }
  if (index < 0) return false;
  list[index] = mergeToolPair(list[index], result);
  return true;
}

/** `messages` with the result paired to its call (or appended as an orphan). Never mutates its input. */
export function pairToolResult(messages, result) {
  const next = [...messages];
  if (!pairToolResultInPlace(next, result)) next.push(result);
  return next;
}

/**
 * Turn the persisted messages of GET /api/chats/:id/messages into transcript entries:
 * internal messages and top-level thoughts are dropped (a sub-agent's thoughts are kept), duplicates
 * removed, and tool_use / tool_result pairs merged into one `tool` entry.
 */
export function buildMessagesFromHistory(messages) {
  const historyMessages = messages;
  // First pass: collect all messages
  const tempMessages = [];
  historyMessages.forEach(msg => {
    const message_type = msg.message_type || 'message';
    // Identity / system scaffolding should not appear in the chat transcript.
    if (msg.internal || message_type === 'internal') {
      return;
    }
    
    // Handle different message types
    if (message_type === 'tool_use') {
      // Format tool use text consistently
      const toolUseText = msg.tool_name && msg.tool_args 
        ? `${msg.tool_name}(${JSON.stringify(msg.tool_args)})`
        : msg.text;
      // Add to temp messages with special role
      tempMessages.push({
        role: 'tool_use',
        text: toolUseText,
        toolData: { name: msg.tool_name || 'unknown', args: msg.tool_args || {} },
        toolName: msg.tool_name || 'unknown',
        args: msg.tool_args || {},
        ...callFields(msg),
        ...(toMillis(msg.created_at) !== undefined ? { startedAt: toMillis(msg.created_at) } : {}),
      });
    } else if (message_type === 'tool_result') {
      // Add to temp messages with special role
      // Extract structured data if available (from new format)
      const resultData = typeof msg.text === 'string' ? (() => {
        try {
          const parsed = JSON.parse(msg.text);
          return parsed;
        } catch {
          return null;
        }
      })() : msg.text;
      
      tempMessages.push({
        role: 'tool_result',
        text: msg.text || '',
        toolData: { 
          result: msg.text || '', 
          name: msg.tool_name || 'unknown', 
          status: msg.status,
          result_content: msg.result_content || (resultData && (resultData.result || resultData.content || resultData)),
          messages: msg.messages || (resultData && (resultData.messages || (resultData.message ? [resultData.message] : null)))
        },
        toolName: msg.tool_name || 'unknown',
        status: msg.status,
        result_content: msg.result_content,
        messages: msg.messages,
        ...callFields(msg),
        ...(toMillis(msg.created_at) !== undefined ? { endedAt: toMillis(msg.created_at) } : {}),
      });
    } else if (message_type === 'thought') {
      // Top-level thoughts are not shown on reload (noisy / often echo the user turn); a sub-agent's
      // thoughts are kept so its card shows them.
      if (!msg.parent_call_id) return;
      tempMessages.push(thoughtEntry(msg));
    } else {
      // Regular messages (user or model). Normalize model → bot for UI.
      const role = msg.role === 'model' ? 'bot' : msg.role;
      tempMessages.push({
        role,
        text: msg.text,
        attachments: msg.attachments || null,
        ...(msg.source ? { source: msg.source } : {}),
      });
    }
  });

  // Drop duplicate user/bot messages from dual-persist bugs (not only consecutive).
  const seen = new Set();
  const deduped = [];
  for (const msg of tempMessages) {
    const isTranscript = msg.role === 'user' || msg.role === 'bot' || msg.role === 'model';
    if (isTranscript) {
      const key = `${msg.role}|${msg.text}`;
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
    }
    deduped.push(msg);
  }
  tempMessages.length = 0;
  tempMessages.push(...deduped);
  
  // Second pass: pair tool_use and tool_result messages (by call id, else by tool name)
  const pairedMessages = [];
  tempMessages.forEach((msg) => {
    if (msg.role === 'tool_result' && pairToolResultInPlace(pairedMessages, msg)) return;
    pairedMessages.push(msg);
  });
  return pairedMessages;
}

/**
 * The transcript entry for a `user_message` frame (a message sent into the open chat from outside this
 * tab), or null when the frame is not for the open chat or carries no text.
 */
export function userMessageFromFrame(frame, activeChatId) {
  const payload = (frame && frame.data) || {};
  if (!frame || !frame.chat_id || frame.chat_id !== activeChatId || typeof payload.text !== 'string') return null;
  return { role: 'user', text: payload.text, ...(payload.source ? { source: payload.source } : {}) };
}

/** True for the `status` frame that says a turn is in progress: sent to a tab that opens or re-opens a chat
 *  while the assistant is still working on it. It is not a transcript message; it only shows "working". */
export function isRunningStatus(frame) {
  return !!(frame && frame.data && frame.data.state === 'running');
}

/**
 * True when a reply frame repeats the transcript's last assistant message: the history loaded after the
 * reply was stored but before this tab was bound to the chat, so the same reply is in the history and
 * arrives again as a frame.
 */
export function isDuplicateReply(messages, text) {
  const last = messages && messages[messages.length - 1];
  return !!last && (last.role === 'bot' || last.role === 'model') && !!text && last.text === text;
}

/** True for the `status` frame that says no turn is running (sent on opening a chat, and in answer to a
 *  stop with nothing to stop): the tab clears a stale "working"; nothing is shown. */
export function isIdleStatus(frame) {
  return !!(frame && frame.data && frame.data.state === 'idle');
}

/** The transcript text for a `status` frame with `state: "cancelled"`: a plain "Stopped" when the user
 *  pressed stop, otherwise the server's reason (time limit, shutdown, deleted chat), or null for any other frame. */
export function cancelledStatusText(frame) {
  if (!frame || !frame.data || frame.data.state !== 'cancelled') return null;
  const message = typeof frame.data.message === 'string' ? frame.data.message : '';
  return /pressed stop/i.test(message) || !message ? 'Stopped' : message;
}
