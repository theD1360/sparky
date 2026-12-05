import React, { useEffect, useMemo, useRef } from 'react';
import { Box } from '@mui/material';
import ChatMessage from './ChatMessage';
import ToolGroup from './ToolGroup';
import ApprovalCard from './ApprovalCard';
import { pulseSx } from './animations';
import { groupMessages, TOOL_ROLES } from './groupMessages';

function TypingIndicator({ label }) {
  return (
    <Box
      role="status"
      sx={{ display: 'flex', alignItems: 'center', gap: 1.25, color: 'text.muted', fontSize: 14 }}
    >
      <Box aria-hidden sx={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
        {['0s', '0.2s', '0.4s'].map((delay) => (
          <Box
            key={delay}
            sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'text.muted', ...pulseSx(delay) }}
          />
        ))}
      </Box>
      {label}
    </Box>
  );
}

/**
 * Scrolling transcript in a centred column. `scrollRef` is attached to the scroll container.
 */
function MessageList({ messages, isTyping, scrollRef, loading = false, onApprovalDecision }) {
  const itemsRef = useRef([]);
  const items = useMemo(() => groupMessages(messages, itemsRef.current), [messages]);
  useEffect(() => {
    itemsRef.current = items;
  }, [items]);
  const hasTools = messages.some((m) => TOOL_ROLES.has(m.role));
  const lastIndex = items.length - 1;

  return (
    <Box ref={scrollRef} sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
      <Box
        role="log"
        aria-label="Conversation"
        aria-live="polite"
        aria-relevant="additions"
        // Busy while a stored history replaces the transcript, so it is not read out as new messages.
        aria-busy={loading}
        sx={{
          maxWidth: 740,
          width: '100%',
          mx: 'auto',
          px: { xs: 2, sm: 3 },
          pt: 2,
          pb: 3,
          display: 'flex',
          flexDirection: 'column',
          gap: '20px',
        }}
      >
        {items.map((item, i) =>
          item.type === 'tools' ? (
            <ToolGroup key={item.key} messages={item.messages} active={isTyping && i === lastIndex} />
          ) : item.message.role === 'approval' ? (
            <ApprovalCard
              key={item.key}
              runId={item.message.runId}
              approvalId={item.message.approvalId}
              actions={item.message.actions}
              expiresAt={item.message.expiresAt}
              state={item.message.state}
              onDecide={onApprovalDecision}
            />
          ) : (
            <ChatMessage
              key={item.key}
              role={item.message.role}
              text={item.message.text}
              attachments={item.message.attachments}
              source={item.message.source}
            />
          )
        )}
        {isTyping && <TypingIndicator label={hasTools ? 'Running tools' : 'Sparky is thinking'} />}
      </Box>
    </Box>
  );
}

export default React.memo(MessageList);
