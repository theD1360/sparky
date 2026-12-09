import React, { useEffect, useState } from 'react';
import { Link as RouterLink, useLocation, useParams } from 'react-router-dom';
import { Alert, Box, Button, Skeleton, Tab, Tabs, Typography } from '@mui/material';
import { ArrowBack as BackIcon, FileDownloadOutlined as DownloadIcon } from '@mui/icons-material';
import Markdown from '../components/chat/Markdown';
import { OriginBadges } from '../components/documents/OriginBadges';
import PlanPanel from '../components/planning/PlanPanel';
import { useDocument } from '../query/hooks/useDocuments';
import { fetchDocumentFile } from '../services/api';
import { formatBytes, formatChars, formatUploaded, saveBlob } from '../utils/documents';

const IMAGE_EXTS = ['png', 'jpg', 'jpeg', 'gif', 'webp'];
const MARKDOWN_EXTS = ['md', 'markdown'];

const extOf = (doc) => {
  const raw = doc.ext || (doc.filename && doc.filename.includes('.') ? doc.filename.split('.').pop() : '');
  return String(raw || '').replace(/^\./, '').toLowerCase();
};

/** How the original can be shown: 'pdf' | 'image' | 'markdown' | 'text', or null for formats with no preview (docx, pptx, xlsx, epub). */
const previewKind = (doc) => {
  if (!doc || !doc.stored) return null;
  const ext = extOf(doc);
  if (ext === 'pdf') return 'pdf';
  if (IMAGE_EXTS.includes(ext)) return 'image';
  if (['docx', 'pptx', 'xlsx', 'epub'].includes(ext)) return null;
  return MARKDOWN_EXTS.includes(ext) ? 'markdown' : 'text';
};

const readText = (blob) =>
  typeof blob.text === 'function'
    ? blob.text()
    : new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(reader.error);
        reader.readAsText(blob);
      });

/** The original file, fetched with the bearer header and shown by kind. Object URLs are revoked on unmount. */
function OriginalView({ doc, kind }) {
  const [state, setState] = useState({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let url = null;
    setState({ status: 'loading' });
    fetchDocumentFile(doc.id)
      .then(async (blob) => {
        if (kind === 'markdown' || kind === 'text') {
          const text = await readText(blob);
          if (!cancelled) setState({ status: 'ready', text });
        } else {
          url = URL.createObjectURL(blob);
          if (cancelled) URL.revokeObjectURL(url);
          else setState({ status: 'ready', url });
        }
      })
      .catch((e) => {
        if (!cancelled) setState({ status: 'error', message: (e && (e.detail || e.message)) || 'Could not load the original.' });
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [doc.id, kind, attempt]);

  if (state.status === 'loading') return <Skeleton variant="rounded" height={320} aria-label="Loading the original" role="status" />;
  if (state.status === 'error') {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => setAttempt((n) => n + 1)}>Retry</Button>}>
        {state.message}
      </Alert>
    );
  }
  if (kind === 'pdf') {
    return (
      <Box
        component="iframe"
        title={doc.filename}
        src={state.url}
        sx={{ display: 'block', width: '100%', height: 'calc(100vh - 220px)', minHeight: 360, border: '1px solid', borderColor: 'divider', borderRadius: '10px' }}
      />
    );
  }
  if (kind === 'image') {
    return <Box component="img" src={state.url} alt={doc.filename} sx={{ display: 'block', maxWidth: '100%', borderRadius: '10px', border: '1px solid', borderColor: 'divider' }} />;
  }
  if (kind === 'markdown') {
    return (
      <Box sx={{ p: 2, border: '1px solid', borderColor: 'divider', borderRadius: '10px' }}>
        <Markdown>{state.text}</Markdown>
      </Box>
    );
  }
  return (
    <Box
      component="pre"
      sx={{ m: 0, p: 2, border: '1px solid', borderColor: 'divider', borderRadius: '10px', fontFamily: 'var(--sp-font-mono)', fontSize: 13, lineHeight: 1.6, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}
    >
      {state.text}
    </Box>
  );
}

function Passages({ passages, activeId }) {
  useEffect(() => {
    if (!activeId) return;
    const el = document.getElementById(activeId);
    if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'start' });
  }, [activeId, passages]);

  if (!passages.length) return <Typography sx={{ fontSize: 14, color: 'text.muted' }}>This document has no passages.</Typography>;
  return (
    <Box component="ol" aria-label="Passages" sx={{ listStyle: 'none', m: 0, p: 0 }}>
      {passages.map((p) => {
        const id = `p-${p.passage}`;
        const active = id === activeId;
        return (
          <Box
            component="li"
            key={id}
            id={id}
            data-active={active ? 'true' : undefined}
            sx={{
              p: 1.5,
              mb: 1,
              minWidth: 0,
              scrollMarginTop: 12,
              border: '1px solid',
              borderColor: active ? 'primary.main' : 'divider',
              bgcolor: active ? 'surface.hover' : 'transparent',
              borderRadius: '10px',
            }}
          >
            <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
              <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{`§${p.passage}`}</Typography>
              {p.heading && <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{p.heading}</Typography>}
            </Box>
            <Markdown sx={{ fontSize: 14 }}>{p.text}</Markdown>
          </Box>
        );
      })}
    </Box>
  );
}

/** One document: its original file (when kept and previewable) and the passages Sparky searches and cites. */
function DocumentViewer() {
  const { docId } = useParams();
  const { hash } = useLocation();
  const { data: doc, isPending, isError, error, refetch } = useDocument(docId);
  const [tab, setTab] = useState(null);
  const [downloadError, setDownloadError] = useState('');

  const hashMatch = /^#p-(\d+)$/.exec(hash || '');
  const activeId = hashMatch ? `p-${hashMatch[1]}` : '';
  useEffect(() => {
    if (activeId) setTab('passages');
  }, [activeId]);

  const kind = previewKind(doc);
  const isPlan = Boolean(doc) && doc.kind === 'plan';
  const tabAvailable = tab === 'passages' || (tab === 'plan' && isPlan) || (tab === 'original' && kind);
  const current = tabAvailable ? tab : activeId ? 'passages' : isPlan ? 'plan' : !kind ? 'passages' : 'original';

  const download = async () => {
    setDownloadError('');
    try {
      saveBlob(await fetchDocumentFile(doc.id), doc.filename);
    } catch (e) {
      setDownloadError((e && (e.detail || e.message)) || `Could not download ${doc.filename}.`);
    }
  };

  const back = (
    <Button component={RouterLink} to="/documents" size="small" startIcon={<BackIcon />} sx={{ mb: 1.5, ml: -1 }}>
      Documents
    </Button>
  );

  let body;
  if (isPending) {
    body = (
      <Box aria-label="Loading document" role="status">
        <Skeleton variant="text" width="40%" height={32} />
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} variant="rounded" height={72} sx={{ mb: 1 }} />
        ))}
      </Box>
    );
  } else if (isError && error && error.status === 404) {
    body = (
      <Box sx={{ textAlign: 'center', py: 4 }}>
        <Typography sx={{ fontWeight: 600 }}>Document not found</Typography>
        <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 1.5 }}>It may have been deleted, or it is not yours.</Typography>
        <Button component={RouterLink} to="/documents" variant="outlined">
          Back to documents
        </Button>
      </Box>
    );
  } else if (isError) {
    body = (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
        {(error && (error.detail || error.message)) || 'Failed to load the document'}
      </Alert>
    );
  } else {
    const passages = Array.isArray(doc.passages) ? doc.passages : [];
    const count = doc.chunks != null ? doc.chunks : passages.length;
    body = (
      <>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5, mb: 1 }}>
          <Box sx={{ minWidth: 0, flex: '1 1 220px' }}>
            <Typography component="h1" sx={{ fontSize: 18, fontWeight: 600, overflowWrap: 'anywhere' }}>
              {doc.filename}
            </Typography>
            <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
              {`${count} ${count === 1 ? 'passage' : 'passages'} · ${typeof doc.bytes === 'number' ? formatBytes(doc.bytes) : `${formatChars(doc.chars)} characters`} · ${formatUploaded(doc.uploaded_at)}`}
            </Typography>
          </Box>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'flex-end', gap: 1, ml: 'auto' }}>
            <OriginBadges item={doc} />
            {doc.stored && (
              <Button size="small" variant="outlined" startIcon={<DownloadIcon />} onClick={download}>
                Download
              </Button>
            )}
          </Box>
        </Box>
        {downloadError && (
          <Alert severity="error" onClose={() => setDownloadError('')} sx={{ mb: 1 }}>
            {downloadError}
          </Alert>
        )}
        <Tabs value={current} onChange={(e, v) => setTab(v)} aria-label="Document views" sx={{ mb: 2, borderBottom: '1px solid', borderColor: 'divider' }}>
          {isPlan && <Tab value="plan" label="Plan" />}
          {kind && <Tab value="original" label="Original" />}
          <Tab value="passages" label="Passages" />
        </Tabs>
        {current === 'plan' ? (
          <PlanPanel docId={doc.id} />
        ) : current === 'original' ? (
          <OriginalView doc={doc} kind={kind} />
        ) : (
          <Passages passages={passages} activeId={activeId} />
        )}
      </>
    );
  }

  return (
    <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
      <Box sx={{ width: '100%', maxWidth: 980, mx: 'auto', px: { xs: 2, sm: 3 }, py: { xs: 2, sm: 3 }, boxSizing: 'border-box' }}>
        {back}
        {body}
      </Box>
    </Box>
  );
}

export default DocumentViewer;
