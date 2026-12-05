import React, { useState, useRef, useEffect } from 'react';
import { Box, ButtonBase, IconButton, Tooltip } from '@mui/material';
import { alpha } from '@mui/material/styles';
import {
  ContentCopy as CopyIcon,
  Check as CheckIcon,
  ErrorOutline as ErrorIcon,
  LightbulbOutlined as LightbulbIcon,
  ExpandMore as ExpandMoreIcon,
  InsertDriveFileOutlined as FileIcon,
} from '@mui/icons-material';
import { apiUrl } from '../../config';
import Markdown from './Markdown';
import { copyText } from './clipboard';
import { announce } from './announce';

const IMAGE_RE = /\.(jpg|jpeg|png|gif|webp|bmp)$/i;

function Attachments({ attachments }) {
  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 1 }}>
      {attachments.map((file, index) => {
        const isImage = file.name && IMAGE_RE.test(file.name);
        const thumb = file.file_id && isImage ? apiUrl(`/file_thumbnail/${file.file_id}`) : null;
        return (
          <Box
            key={`${file.file_id || file.name}-${index}`}
            title={file.description || file.name}
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              maxWidth: 240,
              height: 36,
              pl: thumb ? 0.5 : 1.25,
              pr: 1.5,
              border: '1px solid',
              borderColor: 'border.default',
              borderRadius: '999px',
              color: 'text.secondary',
              fontSize: 13,
            }}
          >
            {thumb ? (
              <Box
                component="img"
                src={thumb}
                alt=""
                sx={{ width: 28, height: 28, borderRadius: '50%', objectFit: 'cover' }}
              />
            ) : (
              <FileIcon sx={{ fontSize: 18 }} />
            )}
            <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {file.name}
            </Box>
          </Box>
        );
      })}
    </Box>
  );
}

/** "via Claude" for a message sent from an external MCP client, else null. */
export function viaLabel(source) {
  if (!source || source.kind !== 'mcp') return null;
  const client = typeof source.client === 'string' ? source.client.trim() : '';
  return `via ${client || 'an external app'}`;
}

function UserMessage({ text, attachments, source }) {
  const via = viaLabel(source);
  return (
    <Box sx={{ alignSelf: 'flex-end', maxWidth: '80%', display: 'flex', flexDirection: 'column', gap: 1, alignItems: 'flex-end' }}>
      {attachments && attachments.length > 0 && <Attachments attachments={attachments} />}
      {text ? (
        <Box
          sx={{
            bgcolor: 'surface.selected',
            color: 'text.primary',
            borderRadius: '20px',
            px: 2,
            py: '10px',
            fontSize: 15,
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
            overflowWrap: 'anywhere',
          }}
        >
          {text}
        </Box>
      ) : null}
      {via ? (
        <Box component="span" sx={{ fontSize: 12, color: 'text.muted', px: 1 }}>
          {via}
        </Box>
      ) : null}
    </Box>
  );
}

function BotMessage({ text }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const handleCopy = async () => {
    if (await copyText(text || '')) {
      announce('Copied');
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    }
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column' }}>
      <Markdown>{text}</Markdown>
      <Box sx={{ display: 'flex', gap: '2px', ml: '-12px', mt: 0.5 }}>
        <Tooltip title={copied ? 'Copied' : 'Copy answer'}>
          <IconButton aria-label="Copy answer" onClick={handleCopy}>
            {copied ? <CheckIcon fontSize="small" /> : <CopyIcon fontSize="small" />}
          </IconButton>
        </Tooltip>
      </Box>
    </Box>
  );
}

function ThoughtMessage({ text }) {
  const [open, setOpen] = useState(false);
  const panelId = useRef(`thought-${Math.random().toString(36).slice(2, 9)}`).current;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start' }}>
      <ButtonBase
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        sx={{
          minHeight: 44,
          gap: 1,
          color: 'text.muted',
          fontSize: 14,
          borderRadius: '10px',
          '&:hover': { color: 'text.secondary' },
        }}
      >
        <LightbulbIcon sx={{ fontSize: 18 }} />
        Thought
        <ExpandMoreIcon
          sx={{ fontSize: 18, transition: 'transform 0.15s', transform: open ? 'rotate(180deg)' : 'none' }}
        />
      </ButtonBase>
      {open && (
        <Box
          id={panelId}
          sx={{ color: 'text.muted', fontSize: 14, lineHeight: 1.6, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', pb: 1 }}
        >
          {text}
        </Box>
      )}
    </Box>
  );
}

function StatusMessage({ text }) {
  return (
    <Box sx={{ textAlign: 'center', color: 'text.muted', fontSize: 13, overflowWrap: 'anywhere' }}>
      {text}
    </Box>
  );
}

function ErrorMessage({ text }) {
  return (
    <Box
      role="alert"
      sx={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 1.25,
        px: 1.75,
        py: 1.25,
        borderRadius: '14px',
        border: '1px solid',
        borderColor: (theme) => alpha(theme.palette.error.main, 0.45),
        fontSize: 14,
        lineHeight: 1.6,
        color: 'text.primary',
        overflowWrap: 'anywhere',
      }}
    >
      <ErrorIcon sx={{ fontSize: 20, mt: '2px', color: 'error.main' }} />
      <Box component="span">{text}</Box>
    </Box>
  );
}

/**
 * One transcript entry. Tool activity is grouped and rendered by MessageList/ToolGroup,
 * so this handles user, assistant, thought, status and error entries.
 */
const ChatMessage = React.memo(function ChatMessage({ role, text, attachments, source }) {
  switch (role) {
    case 'user':
      return <UserMessage text={text} attachments={attachments} source={source} />;
    case 'status':
    case 'system':
      return <StatusMessage text={text} />;
    case 'error':
      return <ErrorMessage text={text} />;
    case 'thought':
      return <ThoughtMessage text={text} />;
    default:
      return <BotMessage text={text} />;
  }
});

export default ChatMessage;
