import React, { useRef, useState } from 'react';
import { alpha } from '@mui/material/styles';
import { Link as RouterLink, useNavigate, useSearchParams } from 'react-router-dom';
import FileTile from '../components/documents/FileTile';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControlLabel,
  IconButton,
  InputAdornment,
  LinearProgress,
  Menu,
  MenuItem,
  Popover,
  Skeleton,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  Add as AddIcon,
  CheckCircleOutline as DoneIcon,
  DescriptionOutlined as DocIcon,
  ClearOutlined as ClearIcon,
  ErrorOutline as ErrorIcon,
  InfoOutlined as InfoIcon,
  MoreVert as MoreIcon,
  SearchOutlined as SearchIcon,
  TuneOutlined as TuneIcon,
  UploadFileOutlined as UploadIcon,
} from '@mui/icons-material';
import { OriginLabel, TeamBadge } from '../components/documents/OriginBadges';
import { useMyTeams } from '../query/hooks/useTeams';
import { ConfirmDialog } from '../components/common';
import { Pill } from '../components/admin/adminUi';
import { announce } from '../components/chat/announce';
import { CollectionsPanel, CollectionDialog, ALL, UNSORTED } from '../components/documents/CollectionsPanel';
import {
  useDocuments,
  useUploadDocument,
  useDeleteDocument,
  useDocumentSearch,
  useCollections,
  useCreateCollection,
  useRenameCollection,
  useDeleteCollection,
  useMoveDocument,
  useReviewDocument,
  useKeepDocument,
} from '../query/hooks/useDocuments';
import { fetchDocumentFile } from '../services/api';
import {
  DOCUMENT_EXTENSIONS,
  documentProblem,
  formatBytes,
  formatChars,
  formatUploaded,
  highlightParts,
  saveBlob,
} from '../utils/documents';

const ACCEPT = DOCUMENT_EXTENSIONS.map((e) => `.${e}`).join(',');

const POLICY =
  'Files here are private to you. Sparky splits them into passages it can search and cite. Supported: txt, md, markdown, rst, csv, pdf, docx, pptx, xlsx and epub, up to 10 MB each. Scanned PDFs are read with OCR. Documents Sparky writes are not used as sources in its answers until you mark them reviewed, and unreviewed ones are deleted with the chat they came from. Files attached in chats are deleted with their chat unless you keep them.';

/** "Today", "Yesterday" or the date, for the day header over a group of rows; '' when the date is unknown. */
const dayKey = (value) => {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '' : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};
const dayLabel = (value) => {
  const key = dayKey(value);
  if (!key) return '';
  const now = new Date();
  if (key === dayKey(now)) return 'Today';
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  return key === dayKey(yesterday) ? 'Yesterday' : formatUploaded(value);
};

const rowSx = { display: 'flex', alignItems: 'center', gap: 1.5, py: 1, px: 1.5, minWidth: 0 };

/** One line of the upload queue: uploading, created, unchanged or an error. */
function UploadRow({ item }) {
  let status = null;
  let text = 'Uploading...';
  let color = 'text.muted';
  if (item.state === 'created') {
    status = <DoneIcon sx={{ fontSize: 16, color: 'success.main' }} />;
    text = `Uploaded (${item.chunks} ${item.chunks === 1 ? 'passage' : 'passages'})`;
  } else if (item.state === 'unchanged') {
    status = <DoneIcon sx={{ fontSize: 16, color: 'text.muted' }} />;
    text = item.collectionName ? `Already uploaded (in ${item.collectionName})` : 'Already uploaded';
  } else if (item.state === 'error') {
    status = <ErrorIcon sx={{ fontSize: 16, color: 'error.main' }} />;
    text = item.message;
    color = 'error.main';
  } else if (item.state === 'queued') {
    text = 'Waiting...';
  } else {
    status = <CircularProgress size={14} aria-label="Uploading" />;
  }
  return (
    <Box component="li" sx={{ ...rowSx, flexWrap: 'wrap' }}>
      <FileTile name={item.name} />
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography noWrap sx={{ fontSize: 14, fontWeight: 500 }}>
          {item.name}
        </Typography>
        {item.state === 'uploading' && <LinearProgress sx={{ mt: 0.75, borderRadius: 1, height: 3 }} />}
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, color, maxWidth: '55%' }}>
        {status}
        <Typography sx={{ fontSize: 12.5, color: 'inherit', overflowWrap: 'anywhere', textAlign: 'right' }}>{text}</Typography>
      </Box>
    </Box>
  );
}

/** One ranked passage: where it came from, its score and the text with the query's words marked. */
function SearchHit({ hit, query, collectionName }) {
  const [open, setOpen] = useState(false);
  // The heading path is shown above, so drop the passage's own leading markdown heading line.
  const body = hit.heading ? (hit.text || '').replace(/^\s*#{1,6}\s+[^\n]*\n+/, '') : hit.text || '';
  const long = body.length > 240;
  return (
    <Box component="li" sx={{ px: 1.5, py: 1.25, minWidth: 0 }}>
      <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
        <Typography
          component={RouterLink}
          to={`/documents/${encodeURIComponent(hit.doc_id)}#p-${hit.passage}`}
          sx={{ fontSize: 14, fontWeight: 600, color: 'inherit', textDecoration: 'none', overflowWrap: 'anywhere', '&:hover': { textDecoration: 'underline' } }}
        >{`${hit.filename} §${hit.passage}`}</Typography>
        {hit.heading && <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{hit.heading}</Typography>}
        <OriginLabel item={hit} />
        {collectionName && <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{collectionName}</Typography>}
        {typeof hit.similarity === 'number' && (
          <Typography sx={{ fontSize: 12, color: 'text.muted', ml: 'auto' }}>{`similarity ${hit.similarity.toFixed(2)}`}</Typography>
        )}
      </Box>
      <Typography
        sx={{
          fontSize: 14,
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
          ...(open ? {} : { display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }),
        }}
      >
        {highlightParts(body, query).map((part, i) =>
          part.match ? (
            <Box component="mark" key={i} sx={{ bgcolor: 'surface.hover', color: 'primary.main', borderRadius: '2px', px: 0.25 }}>
              {part.text}
            </Box>
          ) : (
            <React.Fragment key={i}>{part.text}</React.Fragment>
          )
        )}
      </Typography>
      {long && (
        <Button size="small" color="inherit" onClick={() => setOpen((v) => !v)} aria-expanded={open} sx={{ mt: 0.25, ml: -0.75, color: 'text.muted', textTransform: 'none' }}>
          {open ? 'Show less' : 'Show more'}
        </Button>
      )}
    </Box>
  );
}

/**
 * Documents: private files split into passages Sparky can search and cite. Rendered inside the app shell
 * (App.js). Uploads run one after another; the list refreshes after each.
 */
function Documents() {
  const { documents, isPending, isError, error, refetch } = useDocuments();
  const upload = useUploadDocument();
  const remove = useDeleteDocument();
  const inputRef = useRef(null);
  const [items, setItems] = useState([]);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [deleteDoc, setDeleteDoc] = useState(null);
  const [actionError, setActionError] = useState('');
  const [text, setText] = useState('');
  const [submitted, setSubmitted] = useState('');
  const [mode, setMode] = useState('hybrid');
  const { collections } = useCollections();
  const createCollection = useCreateCollection();
  const renameCollection = useRenameCollection();
  const deleteCollection = useDeleteCollection();
  const moveDoc = useMoveDocument();
  const review = useReviewDocument();
  const keepDoc = useKeepDocument();
  const navigate = useNavigate();
  const [origin, setOrigin] = useState('all');
  const [includeGenerated, setIncludeGenerated] = useState(true);
  const [selected, setSelected] = useState(ALL);
  const dragDepth = useRef(0);
  const [optionsAnchor, setOptionsAnchor] = useState(null);
  const [collectionDialog, setCollectionDialog] = useState({ open: false, collection: null });
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [rowMenu, setRowMenu] = useState({ anchor: null, doc: null });
  const [moveDocTarget, setMoveDocTarget] = useState(null);
  const [moveTo, setMoveTo] = useState('');
  const [params, setParams] = useSearchParams();
  const { teams } = useMyTeams();
  // Teams where the viewer may add and change documents; a team's collection is read-only for everyone else.
  const writableTeams = teams.filter((t) => (t.my_permissions || []).includes('team.documents.write'));
  const writableTeamIds = new Set(writableTeams.map((t) => t.id));
  const canWrite = (item) => !item || !item.team_id || writableTeamIds.has(item.team_id);
  const teamFilter = params.get('team') || '';
  const teamFilterName = teamFilter ? (teams.find((t) => t.id === teamFilter) || {}).name || 'this team' : '';
  const inTeamFilter = (item) => !teamFilter || item.team_id === teamFilter;
  const clearTeamFilter = () => {
    const next = new URLSearchParams(params);
    next.delete('team');
    setParams(next, { replace: true });
  };
  const shownCollections = collections.filter(inTeamFilter);
  const collectionById = (id) => collections.find((c) => c.id === id);
  const collectionName = (id) => {
    if (!id) return 'Unsorted';
    const c = collectionById(id);
    if (!c) return '';
    return c.team_name ? `${c.team_name} / ${c.name}` : c.name;
  };
  const scopeId = selected === ALL ? undefined : selected;
  const scopeLabel = selected === ALL ? 'all documents' : selected === UNSORTED ? 'Unsorted' : collectionName(selected) || 'this collection';
  const uploadTarget = selected === ALL || selected === UNSORTED ? '' : selected;
  const uploadLabel = collectionName(uploadTarget || null);
  const search = useDocumentSearch(submitted, { mode, collectionId: scopeId, includeGenerated });
  const inOrigin = (d) =>
    origin === 'all' ||
    (origin === 'plan' ? d.kind === 'plan' : origin === 'generated' ? d.source === 'generated' : origin === 'chat_upload' ? d.source === 'chat_upload' : d.source !== 'generated' && d.source !== 'chat_upload');
  const inScope = (d) =>
    inOrigin(d) && inTeamFilter(d) && (selected === ALL || (selected === UNSORTED ? !d.collection_id : d.collection_id === selected));
  const scopedDocuments = documents.filter(inScope);
  const selectCollection = (id) => {
    setSelected(id);
  };
  const needle = text.trim().toLowerCase();
  const shownDocuments = needle ? scopedDocuments.filter((d) => d.filename.toLowerCase().includes(needle)) : scopedDocuments;
  const submitSearch = (e) => {
    e.preventDefault();
    setSubmitted(text.trim());
  };
  const clearSearch = () => {
    setText('');
    setSubmitted('');
  };

  const patch = (key, fields) => setItems((list) => list.map((i) => (i.key === key ? { ...i, ...fields } : i)));

  const uploadFiles = async (fileList) => {
    const files = Array.from(fileList || []);
    if (files.length === 0 || busy) return;
    const stamp = Date.now();
    const batch = files.map((file, n) => {
      const problem = documentProblem(file);
      return { key: `${stamp}-${n}`, name: file.name, file, state: problem ? 'error' : 'queued', message: problem };
    });
    setItems(batch.map(({ file, ...rest }) => rest));
    setBusy(true);
    for (const entry of batch) {
      if (entry.state === 'error') continue;
      patch(entry.key, { state: 'uploading' });
      try {
        const result = await upload.mutateAsync({ file: entry.file, collectionId: uploadTarget || null });
        const unchanged = result && result.status === 'unchanged';
        patch(entry.key, {
          state: unchanged ? 'unchanged' : 'created',
          chunks: (result && result.chunks) || 0,
          collectionName: collectionName((result && result.collection_id) || null),
        });
        announce(unchanged ? `${entry.name} was already uploaded` : `${entry.name} uploaded`);
      } catch (e) {
        patch(entry.key, { state: 'error', message: (e && (e.detail || e.message)) || 'Upload failed' });
      }
    }
    setBusy(false);
  };

  const onPick = (e) => {
    uploadFiles(e.target.files);
    e.target.value = '';
  };
  const hasFiles = (e) => {
    const types = e.dataTransfer && e.dataTransfer.types;
    return !types || Array.from(types).includes('Files');
  };
  const onDragEnter = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth.current += 1;
    setDragging(true);
  };
  const onDragOver = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
  };
  const onDragLeave = (e) => {
    if (!hasFiles(e)) return;
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  };
  const onDrop = (e) => {
    e.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    uploadFiles(e.dataTransfer && e.dataTransfer.files);
  };

  const fail = (e, fallback) => setActionError((e && (e.detail || e.message)) || fallback);
  const confirmDeleteCollection = async () => {
    const c = deleteTarget;
    setActionError('');
    try {
      await deleteCollection.mutateAsync({ id: c.id });
      if (selected === c.id) selectCollection(ALL);
      announce(`${c.name} deleted`);
    } catch (e) {
      fail(e, `Could not delete ${c.name}.`);
    }
    setDeleteTarget(null);
  };
  const submitCollection = (name, teamId) =>
    collectionDialog.collection
      ? renameCollection.mutateAsync({ id: collectionDialog.collection.id, name })
      : teamId
        ? createCollection.mutateAsync({ name, teamId })
        : createCollection.mutateAsync(name);
  const download = async (doc) => {
    setActionError('');
    try {
      saveBlob(await fetchDocumentFile(doc.id), doc.filename);
    } catch (e) {
      fail(e, `Could not download ${doc.filename}.`);
    }
  };
  const setReviewed = async (doc, reviewed) => {
    setActionError('');
    try {
      await review.mutateAsync({ id: doc.id, reviewed });
      announce(`${doc.filename} marked as ${reviewed ? 'reviewed' : 'unreviewed'}`);
    } catch (e) {
      fail(e, `Could not update ${doc.filename}.`);
    }
  };
  const setKept = async (doc, kept) => {
    setActionError('');
    try {
      await keepDoc.mutateAsync({ id: doc.id, kept });
      announce(`${doc.filename} ${kept ? 'kept in the library' : 'removed from the library'}`);
    } catch (e) {
      fail(e, `Could not update ${doc.filename}.`);
    }
  };
  const confirmMove = async () => {
    const doc = moveDocTarget;
    setActionError('');
    try {
      await moveDoc.mutateAsync({ id: doc.id, collectionId: moveTo || null });
      announce(`${doc.filename} moved`);
    } catch (e) {
      fail(e, `Could not move ${doc.filename}.`);
    }
    setMoveDocTarget(null);
  };

  const confirmDelete = async () => {
    const doc = deleteDoc;
    setActionError('');
    try {
      await remove.mutateAsync({ id: doc.id });
      announce(`${doc.filename} deleted`);
    } catch (e) {
      setActionError((e && (e.detail || e.message)) || `Could not delete ${doc.filename}.`);
    }
    setDeleteDoc(null);
  };

  const chooseFiles = () => inputRef.current && inputRef.current.click();
  const count = submitted ? scopedDocuments.length : shownDocuments.length;
  const unreviewed = documents.filter((d) => inTeamFilter(d) && d.source === 'generated' && d.kind !== 'plan' && d.reviewed === false).length;
  const mutedBtn = { color: 'text.muted', textTransform: 'none' };

  return (
    <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
      <Box sx={{ width: '100%', maxWidth: 1180, mx: 'auto', px: { xs: 2, sm: 3 }, py: { xs: 2, sm: 3 }, boxSizing: 'border-box' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2.5, minWidth: 0, flexWrap: 'wrap' }}>
          <Typography component="h1" sx={{ fontSize: 24, fontWeight: 600, letterSpacing: '-0.01em' }}>
            Documents
          </Typography>
          {!isPending && !isError && <Pill>{count}</Pill>}
          <Tooltip title={POLICY} enterTouchDelay={0} leaveTouchDelay={8000}>
            <IconButton size="small" sx={{ color: 'text.muted' }} aria-label="About documents">
              <InfoIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Box sx={{ flex: 1 }} />
          {busy && (
            <Typography role="status" noWrap sx={{ fontSize: 13, color: 'text.muted', minWidth: 0, display: { xs: 'none', sm: 'block' } }}>
              {`Uploading to ${uploadLabel}`}
            </Typography>
          )}
          <Button variant="outlined" startIcon={<AddIcon />} onClick={() => setCollectionDialog({ open: true, collection: null })} sx={{ flexShrink: 0 }}>
            New collection
          </Button>
          <Button variant="contained" startIcon={<UploadIcon />} disabled={busy} onClick={chooseFiles} sx={{ flexShrink: 0 }}>
            Upload
          </Button>
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={ACCEPT}
            hidden
            aria-label="Choose files to upload"
            data-testid="file-input"
            onChange={onPick}
          />
        </Box>

        {unreviewed > 0 && (
          <Box
            role="status"
            sx={(theme) => ({
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              mb: 2,
              px: 1.75,
              py: 1,
              borderRadius: '10px',
              fontSize: 13.5,
              color: 'warning.main',
              bgcolor: alpha(theme.palette.warning.main, 0.12),
              border: 1,
              borderColor: alpha(theme.palette.warning.main, 0.3),
            })}
          >
            <Box component="span" sx={{ fontWeight: 600 }}>Needs review</Box>
            <Box component="span" sx={{ color: 'text.secondary' }}>
              {`· ${unreviewed} ${unreviewed === 1 ? 'document' : 'documents'} written by Sparky ${unreviewed === 1 ? 'is' : 'are'} waiting for you`}
            </Box>
          </Box>
        )}

        <Box sx={{ display: 'flex', flexDirection: { xs: 'column', md: 'row' }, gap: { xs: 1.5, md: 3 }, alignItems: { md: 'flex-start' } }}>
          <Box
            data-testid="drop-zone"
            onDragEnter={onDragEnter}
            onDragOver={onDragOver}
            onDragLeave={onDragLeave}
            onDrop={onDrop}
            sx={{ position: 'relative', flex: 1, minWidth: 0, width: '100%', minHeight: 240 }}
          >
            {dragging && (
              <Box
                aria-hidden="true"
                sx={{
                  position: 'absolute',
                  inset: 0,
                  zIndex: 2,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  textAlign: 'center',
                  p: 2,
                  pointerEvents: 'none',
                  border: '2px dashed',
                  borderColor: 'primary.main',
                  borderRadius: '10px',
                  bgcolor: 'surface.hover',
                  opacity: 0.97,
                  color: 'primary.main',
                  fontSize: 15,
                  fontWeight: 500,
                }}
              >
                {`Drop files to upload to ${uploadLabel}`}
              </Box>
            )}

            {teamFilter && (
              <Box sx={{ mb: 1.5 }}>
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Showing ${teamFilterName} only`}
                  onDelete={clearTeamFilter}
                  deleteIcon={<ClearIcon aria-label="Show all documents" />}
                />
              </Box>
            )}

            <Box component="form" role="search" onSubmit={submitSearch} sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mb: 2 }}>
              <TextField
                size="small"
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={selected === ALL ? 'Search names or passages…' : `Search in ${scopeLabel}`}
                inputProps={{ 'aria-label': 'Search documents', maxLength: 500 }}
                sx={{ flex: '1 1 200px', minWidth: 0 }}
                InputProps={{
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon fontSize="small" sx={{ color: 'text.muted' }} />
                    </InputAdornment>
                  ),
                  endAdornment: text ? (
                    <InputAdornment position="end">
                      <IconButton size="small" aria-label="Clear search" onClick={clearSearch}>
                        <ClearIcon fontSize="small" />
                      </IconButton>
                    </InputAdornment>
                  ) : null,
                }}
              />
              <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>
                <TextField
                  select
                  size="small"
                  value={origin}
                  onChange={(e) => setOrigin(e.target.value)}
                  SelectProps={{ native: true }}
                  inputProps={{ 'aria-label': 'Origin' }}
                  sx={{ width: 160 }}
                >
                  <option value="all">All</option>
                  <option value="uploaded">Uploaded</option>
                  <option value="generated">Written by Sparky</option>
                  <option value="plan">Plans</option>
                  <option value="chat_upload">Chat attachments</option>
                </TextField>
                <Tooltip title="Search options">
                  <IconButton aria-label="Search options" onClick={(e) => setOptionsAnchor(e.currentTarget)} sx={{ color: 'text.muted' }}>
                    <TuneIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
              <Popover
                open={Boolean(optionsAnchor)}
                anchorEl={optionsAnchor}
                onClose={() => setOptionsAnchor(null)}
                anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
                transformOrigin={{ vertical: 'top', horizontal: 'right' }}
              >
                <Box sx={{ p: 2, maxWidth: 320, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
                  <Typography sx={{ fontSize: 12, color: 'text.muted' }}>Passage search mode</Typography>
                  <ToggleButtonGroup size="small" exclusive value={mode} onChange={(e, v) => v && setMode(v)} aria-label="Search mode">
                    <ToggleButton value="hybrid">Hybrid</ToggleButton>
                    <ToggleButton value="vector">Meaning only</ToggleButton>
                  </ToggleButtonGroup>
                  <FormControlLabel
                    sx={{ m: 0 }}
                    control={<Checkbox size="small" checked={includeGenerated} onChange={(e) => setIncludeGenerated(e.target.checked)} />}
                    label={<Typography sx={{ fontSize: 14 }}>Include unreviewed documents written by Sparky</Typography>}
                  />
                </Box>
              </Popover>
            </Box>

            {submitted && (
              <Box component="section" aria-label="Search results" sx={{ mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
                  <Typography sx={{ fontSize: 13, color: 'text.muted', flex: 1, minWidth: 0 }} noWrap>
                    {search.isSuccess
                      ? `${search.hits.length} ${search.hits.length === 1 ? 'passage' : 'passages'} for “${submitted}”`
                      : `Searching for “${submitted}”`}
                  </Typography>
                  <Button size="small" color="inherit" onClick={clearSearch} sx={mutedBtn}>
                    Clear
                  </Button>
                </Box>
                {search.isFetching && (
                  <Box role="status" aria-label="Searching">
                    <Skeleton variant="rounded" height={72} sx={{ mb: 1 }} />
                  </Box>
                )}
                {!search.isFetching && search.isError && (
                  <Alert severity="error">{(search.error && (search.error.detail || search.error.message)) || 'Search failed.'}</Alert>
                )}
                {!search.isFetching && !search.isError && search.isSuccess && search.hits.length === 0 && (
                  <Typography sx={{ fontSize: 14, color: 'text.muted' }}>No matching passages in your documents.</Typography>
                )}
                {!search.isFetching && search.hits.length > 0 && (
                  <Box
                    component="ul"
                    aria-label="Matching passages"
                    sx={{ listStyle: 'none', m: 0, p: 0, border: 1, borderColor: 'border.default', borderRadius: '14px', bgcolor: 'surface.paper', overflow: 'hidden', '& > li + li': { borderTop: 1, borderColor: 'border.default' } }}
                  >
                    {search.hits.map((hit) => (
                      <SearchHit
                        key={`${hit.doc_id}-${hit.chunk_index}`}
                        hit={hit}
                        query={submitted}
                        collectionName={collectionName((documents.find((d) => d.id === hit.doc_id) || {}).collection_id || null)}
                      />
                    ))}
                  </Box>
                )}
              </Box>
            )}

            {actionError && (
              <Alert severity="error" onClose={() => setActionError('')} sx={{ mb: 2 }}>
                {actionError}
              </Alert>
            )}

            {isPending && (
              <Box aria-label="Loading documents" role="status">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} variant="rounded" height={52} sx={{ mb: 1 }} />
                ))}
              </Box>
            )}
            {isError && (
              <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
                {(error && (error.detail || error.message)) || 'Could not load documents.'}
              </Alert>
            )}

            {!submitted && !isPending && !isError && (items.length > 0 || shownDocuments.length > 0) && (
              <Box sx={{ border: 1, borderColor: 'border.default', borderRadius: '14px', bgcolor: 'surface.paper', overflow: 'hidden', '& > ul + ul': { borderTop: 1, borderColor: 'border.default' } }}>
                {items.length > 0 && (
                  <Box component="ul" aria-label="Uploads" sx={{ listStyle: 'none', m: 0, p: 0, '& > li + li': { borderTop: 1, borderColor: 'border.default' } }}>
                    {items.map((item) => (
                      <UploadRow key={item.key} item={item} />
                    ))}
                  </Box>
                )}
                {shownDocuments.length > 0 && (
                  <Box component="ul" aria-label="Documents" sx={{ listStyle: 'none', m: 0, p: 0, '& > li + li': { borderTop: 1, borderColor: 'border.default' } }}>
                    {shownDocuments.map((doc, i) => (
                      <Box component="li" key={doc.id} sx={{ minWidth: 0 }}>
                      {dayLabel(doc.uploaded_at) && (i === 0 || dayKey(doc.uploaded_at) !== dayKey(shownDocuments[i - 1].uploaded_at)) && (
                        <Box aria-hidden="true" sx={{ px: 1.5, pt: 1.25, pb: 0.5, fontSize: 12, fontWeight: 600, letterSpacing: '0.06em', textTransform: 'uppercase', color: 'text.muted', bgcolor: 'surface.sidebar' }}>
                          {dayLabel(doc.uploaded_at)}
                        </Box>
                      )}
                      <Box sx={{ ...rowSx, py: 1.25, '&:hover': { bgcolor: 'surface.hover' } }}>
                        <FileTile name={doc.filename} />
                        <Box sx={{ minWidth: 0, flex: 1 }}>
                          <Typography
                            noWrap
                            component={RouterLink}
                            to={`/documents/${encodeURIComponent(doc.id)}`}
                            sx={{ display: 'block', fontSize: 14, fontWeight: 500, color: 'inherit', textDecoration: 'none', '&:hover': { textDecoration: 'underline' } }}
                          >
                            {doc.filename}
                          </Typography>
                          <Typography noWrap sx={{ fontSize: 12.5, color: 'text.muted' }}>
                            {`${doc.chunks} ${doc.chunks === 1 ? 'passage' : 'passages'} · ${typeof doc.bytes === 'number' ? formatBytes(doc.bytes) : `${formatChars(doc.chars)} characters`} · ${formatUploaded(doc.uploaded_at)}`}
                            {doc.team_id ? ` · uploaded by ${doc.uploader || 'deleted user'}` : ''}
                          </Typography>
                        </Box>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexShrink: 0, minWidth: 0 }}>
                          <TeamBadge item={doc} />
                          <OriginLabel item={doc} />
                          {selected === ALL && (
                            <Typography noWrap sx={{ fontSize: 12.5, color: 'text.muted', maxWidth: 110, display: { xs: 'none', sm: 'block' } }}>
                              {collectionName(doc.collection_id || null)}
                            </Typography>
                          )}
                          <IconButton aria-label={`Options for ${doc.filename}`} size="small" sx={{ color: 'text.muted' }} onClick={(e) => setRowMenu({ anchor: e.currentTarget, doc })}>
                            <MoreIcon fontSize="small" />
                          </IconButton>
                        </Box>
                      </Box>
                      </Box>
                    ))}
                  </Box>
                )}
              </Box>
            )}

            {!submitted && !isPending && !isError && scopedDocuments.length > 0 && shownDocuments.length === 0 && (
              <Typography sx={{ fontSize: 14, color: 'text.muted' }}>No document names match.</Typography>
            )}
            {!isPending && !isError && scopedDocuments.length === 0 && items.length === 0 && (
              <Box sx={{ textAlign: 'center', py: 6 }}>
                <DocIcon sx={{ fontSize: 32, color: 'text.muted' }} />
                <Typography sx={{ fontWeight: 600, mt: 1 }}>{documents.length === 0 ? 'No documents yet' : 'No documents here'}</Typography>
                <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 2 }}>Upload a file and ask Sparky about it.</Typography>
                <Button variant="outlined" startIcon={<UploadIcon />} disabled={busy} onClick={chooseFiles}>
                  Choose files
                </Button>
                <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 1 }}>or drag files here</Typography>
              </Box>
            )}
          </Box>
          <CollectionsPanel
            collections={shownCollections}
            selected={selected}
            onSelect={selectCollection}
            allCount={documents.filter(inTeamFilter).length}
            unsortedCount={teamFilter ? 0 : documents.filter((d) => !d.collection_id).length}
            hideUnsorted={Boolean(teamFilter)}
            canManage={canWrite}
            onRename={(c) => setCollectionDialog({ open: true, collection: c })}
            onDelete={setDeleteTarget}
          />
        </Box>
      </Box>

      <Menu anchorEl={rowMenu.anchor} open={Boolean(rowMenu.anchor)} onClose={() => setRowMenu({ anchor: null, doc: null })}>
        <MenuItem
          onClick={() => {
            const d = rowMenu.doc;
            setRowMenu({ anchor: null, doc: null });
            navigate(`/documents/${encodeURIComponent(d.id)}`);
          }}
        >
          Open
        </MenuItem>
        <Tooltip title={rowMenu.doc && !rowMenu.doc.stored ? 'Original not kept — re-upload to enable' : ''}>
          <span>
            <MenuItem
              disabled={!rowMenu.doc || !rowMenu.doc.stored}
              onClick={() => {
                const d = rowMenu.doc;
                setRowMenu({ anchor: null, doc: null });
                download(d);
              }}
            >
              Download
            </MenuItem>
          </span>
        </Tooltip>
        {rowMenu.doc && canWrite(rowMenu.doc) && rowMenu.doc.source === 'generated' && rowMenu.doc.kind !== 'plan' && (
          <MenuItem
            onClick={() => {
              const d = rowMenu.doc;
              setRowMenu({ anchor: null, doc: null });
              setReviewed(d, d.reviewed === false);
            }}
          >
            {rowMenu.doc.reviewed === false ? 'Mark as reviewed' : 'Mark as unreviewed'}
          </MenuItem>
        )}
        {rowMenu.doc && rowMenu.doc.source === 'chat_upload' && (
          <MenuItem
            onClick={() => {
              const d = rowMenu.doc;
              setRowMenu({ anchor: null, doc: null });
              setKept(d, d.kept === false);
            }}
          >
            {rowMenu.doc.kept === false ? 'Keep in library' : 'Remove from library'}
          </MenuItem>
        )}
        {rowMenu.doc && (rowMenu.doc.source === 'generated' || rowMenu.doc.source === 'chat_upload') && rowMenu.doc.chat_id && (
          <MenuItem
            onClick={() => {
              const d = rowMenu.doc;
              setRowMenu({ anchor: null, doc: null });
              navigate(`/chat/${d.chat_id}`);
            }}
          >
            Open chat
          </MenuItem>
        )}
        {rowMenu.doc && canWrite(rowMenu.doc) && (
          <MenuItem
            onClick={() => {
              const d = rowMenu.doc;
              setRowMenu({ anchor: null, doc: null });
              setMoveTo(d.collection_id || '');
              setMoveDocTarget(d);
            }}
          >
            Move to…
          </MenuItem>
        )}
        {rowMenu.doc && canWrite(rowMenu.doc) && <Divider />}
        {rowMenu.doc && canWrite(rowMenu.doc) && (
          <MenuItem
            sx={{ color: 'error.main' }}
            onClick={() => {
              const d = rowMenu.doc;
              setRowMenu({ anchor: null, doc: null });
              setDeleteDoc(d);
            }}
          >
            Delete
          </MenuItem>
        )}
      </Menu>

      <Dialog open={Boolean(moveDocTarget)} onClose={() => setMoveDocTarget(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{moveDocTarget ? `Move "${moveDocTarget.filename}"` : 'Move document'}</DialogTitle>
        <DialogContent>
          <TextField select fullWidth margin="dense" label="Collection" value={moveTo} onChange={(e) => setMoveTo(e.target.value)} SelectProps={{ native: true }}>
            {/* a team's document can only go back to Unsorted / personal collections by the person who uploaded it (the server enforces it) */}
            <option value="">Unsorted</option>
            <optgroup label="Personal">
              {collections.filter((c) => !c.team_id).map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </optgroup>
            {writableTeams.map((t) => {
              const own = collections.filter((c) => c.team_id === t.id);
              return own.length ? (
                <optgroup key={t.id} label={t.name}>
                  {own.map((c) => (
                    <option key={c.id} value={c.id}>{c.name}</option>
                  ))}
                </optgroup>
              ) : null;
            })}
          </TextField>
          {(() => {
            const target = collectionById(moveTo);
            const sharing = target && target.team_id && !(moveDocTarget && moveDocTarget.team_id === target.team_id);
            return sharing ? (
              <Alert severity="warning" sx={{ mt: 1 }}>
                {`This shares "${moveDocTarget ? moveDocTarget.filename : 'the document'}" with every member of ${target.team_name}. They can read, search and cite it, and anyone with the team's document permission can change or delete it.`}
              </Alert>
            ) : null;
          })()}
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={() => setMoveDocTarget(null)}>Cancel</Button>
          <Button variant="contained" onClick={confirmMove} disabled={moveDoc.isPending}>
            {(() => {
              const target = collectionById(moveTo);
              return target && target.team_id && !(moveDocTarget && moveDocTarget.team_id === target.team_id) ? 'Share and move' : 'Move';
            })()}
          </Button>
        </DialogActions>
      </Dialog>

      <CollectionDialog
        open={collectionDialog.open}
        collection={collectionDialog.collection}
        teams={writableTeams}
        defaultTeamId={teamFilter && writableTeamIds.has(teamFilter) ? teamFilter : ''}
        onSubmit={submitCollection}
        onClose={() => setCollectionDialog((d) => ({ ...d, open: false }))}
      />
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={deleteTarget ? `Delete "${deleteTarget.name}"?` : 'Delete collection?'}
        message={
          deleteTarget && deleteTarget.team_id
            ? `This deletes the collection and its ${deleteTarget.documents} ${deleteTarget.documents === 1 ? 'document' : 'documents'} (with the original files) for everyone in ${deleteTarget.team_name}. This can't be undone.`
            : 'The documents in it are not deleted: they move to Unsorted.'
        }
        confirmLabel="Delete"
        destructive
        busy={deleteCollection.isPending}
        onConfirm={confirmDeleteCollection}
        onClose={() => setDeleteTarget(null)}
      />
      <ConfirmDialog
        open={Boolean(deleteDoc)}
        title={deleteDoc ? `Delete "${deleteDoc.filename}"?` : 'Delete document?'}
        message="Sparky can no longer search or cite it. This can't be undone."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={confirmDelete}
        onClose={() => setDeleteDoc(null)}
      />
    </Box>
  );
}

export default Documents;
