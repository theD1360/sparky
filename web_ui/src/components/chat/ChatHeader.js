import React from 'react';
import { Box, ButtonBase, IconButton, Tooltip } from '@mui/material';
import { LEARNING_OFF_HELP, speakerHelp } from '../../query/chatCache';
import {
  ExpandMore as ExpandMoreIcon,
  HelpOutline as HelpIcon,
  PsychologyAltOutlined as LearningIcon,
  RecordVoiceOverOutlined as SpeakerIcon,
  ViewSidebarOutlined as SidebarIcon,
} from '@mui/icons-material';

/** Small dot + "N% of context" with exact numbers in a tooltip. Hidden until there is usage. */
function ContextIndicator({ used, max, usage, estimated, compact }) {
  if (!used) return null;
  const ratio = used / max;
  const percent = ratio > 0 && ratio < 0.01 ? '<1' : String(Math.round(ratio * 100));
  const color = ratio > 0.9 ? 'error.main' : ratio >= 0.7 ? 'warning.main' : 'success.main';
  const tip = [
    `Context used: ${used.toLocaleString()} of ${max.toLocaleString()} tokens`,
    `Input ${usage.input_tokens.toLocaleString()}, output ${usage.output_tokens.toLocaleString()}` +
      (usage.cached_tokens ? `, cached ${usage.cached_tokens.toLocaleString()}` : ''),
    `Estimated: ${estimated.toLocaleString()}`,
  ].join('\n');

  return (
    <Tooltip title={<span style={{ whiteSpace: 'pre-line' }}>{tip}</span>}>
      <Box
        tabIndex={0}
        role="img"
        aria-label={`${percent}% of context used`}
        sx={{ display: 'flex', alignItems: 'center', gap: 0.75, fontSize: 12, color: 'text.muted', px: 0.5, borderRadius: '6px' }}
      >
        <Box sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: color }} />
        {!compact && `${percent}% of context`}
      </Box>
    </Tooltip>
  );
}

/**
 * Slim 56px header: sidebar toggle (when the sidebar is hidden), chat title button
 * (opens the chat actions menu), context indicator, the details-panel toggle (`rail`: `{open, onToggle,
 * controls}`, only in a chat) and help.
 */
function ChatHeader({
  title,
  showSidebarToggle,
  onToggleSidebar,
  onOpenTitleMenu,
  onOpenHelp,
  tokenUsage,
  estimatedTokens,
  maxTokens,
  isSmallMobile,
  learningEnabled = true,
  speaker = '',
  hasUnread = false,
  rail = null,
  showContext = true,
}) {
  const used = Math.max(tokenUsage.total_tokens, estimatedTokens);
  return (
    <Box
      component="header"
      sx={{
        height: 56,
        flexShrink: 0,
        boxSizing: 'border-box',
        px: { xs: 1, sm: 2 },
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 1.5,
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
        {showSidebarToggle && (
          <IconButton aria-label={hasUnread ? 'Open sidebar, unread messages' : 'Open sidebar'} onClick={onToggleSidebar} sx={{ position: 'relative' }}>
            <SidebarIcon />
            {hasUnread && (
              <Box
                component="span"
                aria-hidden="true"
                data-testid="sidebar-unread-dot"
                sx={{ position: 'absolute', top: 8, right: 8, width: 8, height: 8, borderRadius: '50%', bgcolor: 'primary.main' }}
              />
            )}
          </IconButton>
        )}
        {title && onOpenTitleMenu ? (
          <ButtonBase
            onClick={onOpenTitleMenu}
            aria-label={`Chat actions for ${title}`}
            aria-haspopup="menu"
            sx={{
              minHeight: 44,
              px: 1.25,
              gap: 0.75,
              borderRadius: '10px',
              fontSize: 15,
              fontWeight: 500,
              color: 'text.primary',
              minWidth: 0,
              '&:hover': { bgcolor: 'surface.hover' },
            }}
          >
            <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {title}
            </Box>
            <ExpandMoreIcon sx={{ fontSize: 18, color: 'text.muted', flexShrink: 0 }} />
          </ButtonBase>
        ) : title ? (
          <Box component="h1" sx={{ m: 0, px: 1.25, fontSize: 15, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {title}
          </Box>
        ) : null}
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexShrink: 0 }}>
        {speaker && (
          <Tooltip title={speakerHelp(speaker)}>
            <Box
              tabIndex={0}
              role="img"
              aria-label={speakerHelp(speaker)}
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 0.5,
                fontSize: 12,
                color: 'text.muted',
                px: 0.75,
                py: 0.25,
                borderRadius: '6px',
                bgcolor: 'surface.hover',
                minWidth: 0,
                maxWidth: isSmallMobile ? 96 : 180,
              }}
            >
              <SpeakerIcon sx={{ fontSize: 16, flexShrink: 0 }} />
              <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {speaker}
              </Box>
            </Box>
          </Tooltip>
        )}
        {!learningEnabled && (
          <Tooltip title={LEARNING_OFF_HELP}>
            <Box
              tabIndex={0}
              role="img"
              aria-label={LEARNING_OFF_HELP}
              sx={{ display: 'flex', alignItems: 'center', gap: 0.5, fontSize: 12, color: 'text.muted', px: 0.5, borderRadius: '6px' }}
            >
              <LearningIcon sx={{ fontSize: 16 }} />
              {!isSmallMobile && 'Not learning'}
            </Box>
          </Tooltip>
        )}
        {showContext && (
          <ContextIndicator
            used={used}
            max={maxTokens}
            usage={tokenUsage}
            estimated={estimatedTokens}
            compact={isSmallMobile}
          />
        )}
        {rail && (
          <Tooltip title={rail.open ? 'Hide details' : 'Show details'}>
            <IconButton
              aria-label={rail.open ? 'Hide details' : 'Show details'}
              aria-expanded={rail.open}
              aria-controls={rail.controls}
              onClick={rail.onToggle}
            >
              <SidebarIcon sx={{ transform: 'scaleX(-1)' }} />
            </IconButton>
          </Tooltip>
        )}
        <Tooltip title="Help (Ctrl+H)">
          <IconButton aria-label="Help" onClick={onOpenHelp}>
            <HelpIcon />
          </IconButton>
        </Tooltip>
      </Box>
    </Box>
  );
}

export default ChatHeader;
