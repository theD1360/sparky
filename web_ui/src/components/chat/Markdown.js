import React, { useState, useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkBreaks from 'remark-breaks';
import { Box, IconButton } from '@mui/material';
import { ContentCopy as CopyIcon, Check as CheckIcon } from '@mui/icons-material';
import { copyText } from './clipboard';
import { announce } from './announce';
import remarkCitations from './remarkCitations';
import CitationChip from './CitationChip';

const nodeText = (node) => {
  if (node === null || node === undefined || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join('');
  if (node.props) return nodeText(node.props.children);
  return '';
};

/** Code block with a Copy button in the top-right corner. */
function CodeBlock({ children }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);

  useEffect(() => () => clearTimeout(timer.current), []);

  const handleCopy = async () => {
    const ok = await copyText(nodeText(children).replace(/\n$/, ''));
    if (ok) {
      announce('Copied');
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    }
  };

  return (
    <Box className="code-block">
      {/* Slim header strip so the button never covers the first line of code. */}
      <Box className="code-block-header">
        <Box component="span" aria-hidden sx={{ fontSize: 12, color: 'text.muted', fontFamily: 'var(--sp-font-sans)' }}>
          {copied ? 'Copied' : ''}
        </Box>
        <IconButton size="small" aria-label="Copy code" onClick={handleCopy}>
          {copied ? <CheckIcon fontSize="small" /> : <CopyIcon fontSize="small" />}
        </IconButton>
      </Box>
      <pre>{children}</pre>
    </Box>
  );
}

const components = {
  pre: CodeBlock,
  table: ({ children }) => (
    <div className="table-scroll">
      <table>{children}</table>
    </div>
  ),
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
};

const citationComponents = {
  ...components,
  'sparky-cite': ({ file, passage }) => <CitationChip file={file} passage={passage} />,
};

const plugins = [remarkGfm, remarkBreaks];
const citationPlugins = [remarkGfm, remarkBreaks, remarkCitations];

const proseSx = {
  fontSize: 15,
  lineHeight: 1.6,
  color: 'text.primary',
  overflowWrap: 'anywhere',
  '& > :first-of-type': { mt: 0 },
  '& > :last-child': { mb: 0 },
  '& p': { m: '0 0 12px' },
  '& h1, & h2, & h3, & h4, & h5, & h6': {
    fontWeight: 600,
    letterSpacing: '-0.01em',
    lineHeight: 1.35,
    m: '20px 0 8px',
  },
  '& h1': { fontSize: 20 },
  '& h2': { fontSize: 17 },
  '& h3': { fontSize: 16 },
  '& h4, & h5, & h6': { fontSize: 15 },
  '& ul, & ol': { m: '0 0 12px', pl: '20px' },
  '& li': { mb: '6px' },
  '& li > p': { m: 0 },
  '& a': { color: 'text.primary', textDecoration: 'underline', textUnderlineOffset: '3px' },
  '& blockquote': {
    m: '0 0 12px',
    pl: 2,
    borderLeft: '2px solid',
    borderColor: 'border.strong',
    color: 'text.secondary',
  },
  '& hr': { border: 0, borderTop: '1px solid', borderColor: 'border.default', my: 2 },
  '& :not(pre) > code': {
    fontFamily: 'var(--sp-font-mono)',
    fontSize: 13,
    bgcolor: 'surface.inlineCode',
    borderRadius: '6px',
    px: '6px',
    py: '2px',
  },
  '& .code-block': {
    m: '4px 0 12px',
    bgcolor: 'surface.code',
    border: '1px solid',
    borderColor: 'border.default',
    borderRadius: '12px',
    overflow: 'hidden',
  },
  '& .code-block-header': {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'flex-end',
    gap: 0.5,
    pr: 0.5,
    minHeight: 36,
    borderBottom: '1px solid',
    borderColor: 'border.default',
  },
  '& .code-block pre': { border: 0, borderRadius: 0, bgcolor: 'transparent' },
  '& pre': {
    m: 0,
    bgcolor: 'surface.code',
    border: '1px solid',
    borderColor: 'border.default',
    borderRadius: '12px',
    p: '14px 16px',
    overflowX: 'auto',
    fontFamily: 'var(--sp-font-mono)',
    fontSize: 13,
    lineHeight: 1.6,
    color: 'text.secondary',
  },
  '& pre code': { fontFamily: 'inherit', fontSize: 'inherit', bgcolor: 'transparent', p: 0 },
  '& .table-scroll': { overflowX: 'auto', m: '0 0 12px' },
  '& table': { borderCollapse: 'collapse', fontSize: 14, minWidth: '100%' },
  '& th, & td': {
    border: '1px solid',
    borderColor: 'border.default',
    p: '8px 12px',
    textAlign: 'left',
    verticalAlign: 'top',
    // The prose box allows breaking anywhere; cells must keep words whole and let .table-scroll scroll.
    overflowWrap: 'normal',
    wordBreak: 'normal',
  },
  // A long identifier/path stays on one line too; only break if a single token is truly huge.
  '& td code, & th code': { overflowWrap: 'normal', wordBreak: 'normal', whiteSpace: 'nowrap' },
  '& th': { fontWeight: 600, bgcolor: 'surface.paper' },
  '& img': { maxWidth: '100%' },
};

/** Styled markdown prose. Used for assistant answers and reports; `citations` turns `[file.md §2]` into links (assistant text only). */
const Markdown = React.memo(function Markdown({ children, sx, citations = false }) {
  return (
    <Box sx={{ ...proseSx, ...sx }}>
      <ReactMarkdown remarkPlugins={citations ? citationPlugins : plugins}
        components={citations ? citationComponents : components}>
        {children || ''}
      </ReactMarkdown>
    </Box>
  );
});

export default Markdown;
