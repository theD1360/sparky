import React, { useState } from 'react';
import { Link as RouterLink, useParams } from 'react-router-dom';
import { Box, Tooltip, Typography } from '@mui/material';
import { DescriptionOutlined as DocIcon } from '@mui/icons-material';
import { useDocuments, useDocument } from '../../query/hooks/useDocuments';

const MAX_NAME = 28;
const PREVIEW = 240;

const ellipsize = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

/** The document a citation points at: exact name, then case-insensitive; ties go to this chat, then the newest. */
export function resolveDocument(documents, filename, chatId) {
  let matches = documents.filter((d) => d.filename === filename);
  if (!matches.length) {
    const lower = filename.toLowerCase();
    matches = documents.filter((d) => (d.filename || '').toLowerCase() === lower);
  }
  if (!matches.length) return null;
  const here = chatId ? matches.filter((d) => d.chat_id === chatId) : [];
  const pool = here.length ? here : matches;
  return [...pool].sort((a, b) => String(b.uploaded_at || '').localeCompare(String(a.uploaded_at || '')))[0];
}

function Preview({ id, passage }) {
  const { data, isLoading, isError } = useDocument(id);
  if (isLoading) return <Typography sx={{ fontSize: 12 }}>Loading…</Typography>;
  if (isError || !data) return <Typography sx={{ fontSize: 12 }}>Preview unavailable</Typography>;
  const p = passage ? (data.passages || []).find((x) => x.passage === passage) : null;
  if (passage && !p) return <Typography sx={{ fontSize: 12 }}>Passage {passage} not found</Typography>;
  const raw = p ? p.text || '' : (data.passages || [])[0]?.text || '';
  // Plain-text preview: drop the passage's own leading markdown heading (the heading path is
  // shown above it) and the emphasis/code markers that would otherwise show as literal characters.
  const text = raw
    .replace(/^\s*#{1,6}\s+[^\n]*\n+/, '')
    .replace(/[`*]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return (
    <Box sx={{ maxWidth: 320 }}>
      {p && p.heading && (
        <Typography sx={{ fontSize: 12, color: 'text.muted', mb: 0.5 }}>{p.heading}</Typography>
      )}
      <Typography sx={{ fontSize: 12, lineHeight: 1.5 }}>{ellipsize(text, PREVIEW)}</Typography>
    </Box>
  );
}

const pillSx = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: '4px',
  px: 0.5,
  fontSize: 12,
  lineHeight: 1.6,
  verticalAlign: 'baseline',
  border: '1px solid',
  borderColor: 'border.default',
  borderRadius: '6px',
  color: 'text.primary',
  textDecoration: 'none',
  whiteSpace: 'nowrap',
};

/** Inline pill for a cited passage; a link into the document viewer when the document still exists. */
export default function CitationChip({ file, passage }) {
  const filename = file || '';
  const n = passage ? parseInt(passage, 10) : 0;
  const { chatId } = useParams();
  const { documents, isLoading } = useDocuments();
  const [open, setOpen] = useState(false);
  const doc = resolveDocument(documents, filename, chatId);
  const label = `${ellipsize(filename, MAX_NAME)}${n ? ` §${n}` : ''}`;
  const icon = <DocIcon sx={{ fontSize: 12 }} aria-hidden />;

  if (!doc) {
    return (
      <Box
        component="span"
        title={isLoading ? undefined : 'Not in your documents'}
        sx={{ ...pillSx, color: isLoading ? 'text.primary' : 'text.muted' }}
      >
        {icon}
        {label}
      </Box>
    );
  }

  return (
    <Tooltip
      enterDelay={200}
      onOpen={() => setOpen(true)}
      title={open ? <Preview id={doc.id} passage={n} /> : ''}
      describeChild
    >
      <Box
        component={RouterLink}
        to={`/documents/${doc.id}${n ? `#p-${n}` : ''}`}
        aria-label={`Open ${filename}${n ? ` passage ${n}` : ''}`}
        sx={{ ...pillSx, '&:hover, &:focus-visible': { bgcolor: 'surface.hover' } }}
      >
        {icon}
        {label}
      </Box>
    </Tooltip>
  );
}
