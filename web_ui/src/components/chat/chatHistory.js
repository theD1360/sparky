/**
 * Turn the persisted messages of GET /api/chats/:id/messages into transcript entries:
 * internal and thought messages are dropped, duplicates removed, and tool_use / tool_result
 * pairs merged into one `tool` entry.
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
        args: msg.tool_args || {}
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
        messages: msg.messages
      });
    } else if (message_type === 'thought') {
      // Skip thought bubbles in history reload (noisy / often echo the user turn).
      return;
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
  
  // Second pass: pair tool_use and tool_result messages
  const pairedMessages = [];
  const toolUseMap = new Map(); // Map tool name to tool_use message index
  
  tempMessages.forEach((msg, index) => {
    if (msg.role === 'tool_use') {
      // Store tool_use for potential pairing
      if (msg.toolName) {
        toolUseMap.set(msg.toolName, pairedMessages.length);
      }
      pairedMessages.push(msg);
    } else if (msg.role === 'tool_result') {
      // Try to find matching tool_use
      if (msg.toolName) {
        const toolUseIndex = toolUseMap.get(msg.toolName);
        if (toolUseIndex !== undefined && toolUseIndex !== null && pairedMessages[toolUseIndex]) {
          // Replace the tool_use message with unified tool message
          const toolUseMsg = pairedMessages[toolUseIndex];
          if (toolUseMsg && toolUseMsg.role === 'tool_use') {
            pairedMessages[toolUseIndex] = {
              role: 'tool',
              toolName: msg.toolName || toolUseMsg.toolName,
              args: (toolUseMsg.toolData && toolUseMsg.toolData.args) || toolUseMsg.args || {},
              result: msg.text || '',
              status: (msg.toolData && msg.toolData.status) || msg.status || 'success',
              toolData: {
                use: toolUseMsg.toolData || { name: toolUseMsg.toolName, args: toolUseMsg.args },
                result: {
                  ...(msg.toolData || { result: msg.text, name: msg.toolName }),
                  result_content: (msg.toolData && msg.toolData.result_content) || msg.result_content,
                  content_type: (msg.toolData && msg.toolData.content_type) || msg.content_type,
                  messages: (msg.toolData && msg.toolData.messages) || msg.messages
                }
              }
            };
            toolUseMap.delete(msg.toolName); // Remove from map
            // Don't add separate tool_result message
            return; // Skip adding this message
          }
        }
      }
      // No matching tool_use found, add as separate tool_result
      pairedMessages.push(msg);
    } else {
      // Regular message, add as-is
      pairedMessages.push(msg);
    }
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
