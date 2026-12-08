import React, { useMemo } from 'react';
import { Box, Typography } from '@mui/material';
import Markdown from '../chat/Markdown';
import { splitSkillMd, formatBytes } from '../../utils/skills';

const codeSx = {
  m: 0,
  p: '10px 12px',
  bgcolor: 'surface.code',
  border: '1px solid',
  borderColor: 'border.default',
  borderRadius: '10px',
  fontFamily: 'var(--sp-font-mono)',
  fontSize: 12.5,
  lineHeight: 1.55,
  color: 'text.secondary',
  overflow: 'auto',
  whiteSpace: 'pre-wrap',
  overflowWrap: 'anywhere',
};

/**
 * A SKILL.md: the frontmatter as plain text, the instructions rendered as markdown. Skill text is third-party
 * content: it goes through the chat's Markdown component, which never renders raw HTML.
 */
export function SkillText({ text, maxHeight = 360 }) {
  const { front, body } = useMemo(() => splitSkillMd(text), [text]);
  return (
    <Box
      // Scrollable region: focusable so a keyboard user can scroll it.
      tabIndex={0}
      role="region"
      aria-label="SKILL.md"
      sx={{ maxHeight, overflowY: 'auto', border: 1, borderColor: 'border.default', borderRadius: '10px', p: 1.5 }}
    >
      {front ? (
        <Box component="pre" sx={{ ...codeSx, mb: 1.5 }}>
          {front}
        </Box>
      ) : null}
      <Markdown>{body}</Markdown>
    </Box>
  );
}

/** Paths and sizes of a skill's files. */
export function SkillFiles({ files }) {
  if (!files || files.length === 0) return null;
  return (
    <Box component="ul" aria-label="Files" sx={{ m: 0, p: 0, listStyle: 'none' }}>
      {files.map((f) => (
        <Box
          component="li"
          key={f.path}
          sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, py: 0.25, fontSize: 13 }}
        >
          <Typography component="span" sx={{ fontFamily: 'var(--sp-font-mono)', fontSize: 12.5, overflowWrap: 'anywhere' }}>
            {f.path}
          </Typography>
          <Typography component="span" sx={{ fontSize: 12.5, color: 'text.muted', flex: 'none' }}>
            {formatBytes(f.size)}
          </Typography>
        </Box>
      ))}
    </Box>
  );
}
