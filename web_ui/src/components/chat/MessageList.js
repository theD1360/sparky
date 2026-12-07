import React, { useEffect, useMemo, useRef } from 'react';
import { Box } from '@mui/material';
import ChatMessage from './ChatMessage';
import ToolGroup from './ToolGroup';
import ApprovalCard from './ApprovalCard';
import SubAgentCard from './SubAgentCard';
import PlanCard from './PlanCard';
import { planRefs } from './planRefs';
import { pulseSx } from './animations';
import { groupMessages } from './groupMessages';
import { nestSubAgents } from './nestSubAgents';
import { approvalDomId, scrollToDomId } from './domIds';
import { typingLabel } from './typingLabel';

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

/** A group of tool steps, and below it a plan card for every plan the group saved (`save_plan`). */
const ToolsWithPlans = React.memo(function ToolsWithPlans({ messages, active, revealRequest }) {
  const plans = useMemo(() => planRefs(messages), [messages]);
  if (plans.length === 0) return <ToolGroup messages={messages} active={active} revealRequest={revealRequest} />;
  return (
    <>
      <ToolGroup messages={messages} active={active} revealRequest={revealRequest} />
      {plans.map((p) => (
        <PlanCard key={p.planId} planId={p.planId} args={p.args} />
      ))}
    </>
  );
});

/**
 * Scrolling transcript in a centred column. `scrollRef` is attached to the scroll container.
 */
function MessageList({ messages, nested: nestedProp = null, isTyping, scrollRef, loading = false, onApprovalDecision, revealRequest = null }) {
  const itemsRef = useRef([]);
  // Sub-agent steps are folded into their `task` card before the rest is grouped.
  // `nested` is normally computed once by the parent (shared with the rail).
  const ownNestedRef = useRef([]);
  const ownNested = useMemo(
    () => (nestedProp ? null : nestSubAgents(messages, ownNestedRef.current)),
    [messages, nestedProp]
  );
  const nested = nestedProp || ownNested;
  const items = useMemo(() => groupMessages(nested, itemsRef.current), [nested]);
  useEffect(() => {
    if (ownNested) ownNestedRef.current = ownNested;
    itemsRef.current = items;
  }, [ownNested, items]);
  const lastIndex = items.length - 1;
  // An unanswered `task` call only runs while the turn does, and only if it is after the last user message.
  const lastUserIndex = items.reduce((acc, item, i) => (item.type === 'message' && item.message.role === 'user' ? i : acc), -1);

  // The rail asked to see a step, card or approval: scroll to it (its group / card opens itself first).
  useEffect(() => {
    if (revealRequest) scrollToDomId(revealRequest.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revealRequest]);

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
            <ToolsWithPlans key={item.key} messages={item.messages} active={isTyping && i === lastIndex} revealRequest={revealRequest} />
          ) : item.type === 'subagent' ? (
            <SubAgentCard
              key={item.key}
              entry={item.message}
              active={isTyping && i > lastUserIndex}
              revealRequest={revealRequest}
            />
          ) : item.message.role === 'approval' ? (
            <Box key={item.key} id={approvalDomId(item.message.approvalId)} tabIndex={-1} sx={{ outline: 'none' }}>
              <ApprovalCard
                runId={item.message.runId}
                approvalId={item.message.approvalId}
                actions={item.message.actions}
                expiresAt={item.message.expiresAt}
                state={item.message.state}
                onDecide={onApprovalDecision}
              />
            </Box>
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
        {isTyping && <TypingIndicator label={typingLabel(messages)} />}
      </Box>
    </Box>
  );
}

export default React.memo(MessageList);
