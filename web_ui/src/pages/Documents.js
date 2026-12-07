import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  FormControlLabel,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Menu,
  MenuItem,
  IconButton,
  Skeleton,
  InputAdornment,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  CheckCircleOutline as DoneIcon,
  DeleteOutline as DeleteIcon,
  DescriptionOutlined as DocIcon,
  ClearOutlined as ClearIcon,
  ErrorOutline as ErrorIcon,
  MoreVert as MoreIcon,
  SearchOutlined as SearchIcon,
  UploadFileOutlined as UploadIcon,
} from '@mui/icons-material';
import { ConfirmDialog } from '../components/common';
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
  openBlankTab,
  showBlobInTab,
  saveBlob,
} from '../utils/documents';

const ACCEPT = DOCUMENT_EXTENSIONS.map((e) => `.${e}`).join(',');

/** One line of the upload queue: uploading, created, unchanged or an error. */
function UploadRow({ item }) {
  let icon = <CircularProgress size={16} aria-label="Uploading" />;
  let text = 'Uploading...';
  let color = 'text.muted';
  if (item.state === 'created') {
    icon = <DoneIcon sx={{ fontSize: 18, color: 'success.main' }} />;
    text = `Uploaded (${item.chunks} ${item.chunks === 1 ? 'passage' : 'passages'})`;
  } else if (item.state === 'unchanged') {
    icon = <DoneIcon sx={{ fontSize: 18, color: 'text.muted' }} />;
    text = item.collectionName ? `Already uploaded (in ${item.collectionName})` : 'Already uploaded';
  } else if (item.state === 'error') {
    icon = <ErrorIcon sx={{ fontSize: 18, color: 'error.main' }} />;
    text = item.message;
    color = 'error.main';
  } else if (item.state === 'queued') {
    icon = <DocIcon sx={{ fontSize: 18, color: 'text.muted' }} />;
    text = 'Waiting...';
  }
  return (
    <Box component="li" sx={{ display: 'flex', alignItems: 'center', gap: 1.25, py: 0.75, minWidth: 0 }}>
      <Box sx={{ display: 'flex', width: 20, justifyContent: 'center', flexShrink: 0 }}>{icon}</Box>
      <Typography noWrap sx={{ fontSize: 14, minWidth: 0, flexShrink: 1 }}>
        {item.name}
      </Typography>
      <Typography sx={{ fontSize: 13, color, ml: 'auto', pl: 1, textAlign: 'right' }}>{text}</Typography>
    </Box>
  );
}

/** "Written by Sparky" (and "Unreviewed" in a warning tone) for documents Sparky saved; nothing for uploads. */
function OriginBadges({ item }) {
  if (!item) return null;
  if (item.source === 'chat_upload') {
    return (
      <>
        <Chip size="small" variant="outlined" label="Chat attachment" />
        {item.kept === false && <Chip size="small" color="warning" variant="outlined" label="Not kept — deleted with its chat" />}
      </>
    );
  }
  if (item.source !== 'generated') return null;
  return (
    <>
      <Chip size="small" variant="outlined" label="Written by Sparky" />
      {item.reviewed === false && <Chip size="small" color="warning" variant="outlined" label="Unreviewed" />}
    </>
  );
}

/** One ranked passage: where it came from, its score and the text with the query's words marked. */
function SearchHit({ hit, query, collectionName }) {
  const [open, setOpen] = useState(false);
  const long = (hit.text || '').length > 400;
  return (
    <Box component="li" sx={{ p: 1.5, mb: 1, border: '1px solid', borderColor: 'divider', borderRadius: '10px' }}>
      <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
        <Typography sx={{ fontSize: 14, fontWeight: 600 }}>{`${hit.filename} §${hit.passage}`}</Typography>
        {hit.heading && <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{hit.heading}</Typography>}
        <OriginBadges item={hit} />
        {collectionName && <Chip size="small" variant="outlined" label={collectionName} />}
        {typeof hit.similarity === 'number' && (
          <Typography sx={{ fontSize: 12, color: 'text.muted', ml: 'auto' }}>{`similarity ${hit.similarity.toFixed(2)}`}</Typography>
        )}
      </Box>
      <Typography
        sx={{
          fontSize: 14,
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
          ...(open ? {} : { display: '-webkit-box', WebkitLineClamp: 6, WebkitBoxOrient: 'vertical', overflow: 'hidden' }),
        }}
      >
        {highlightParts(hit.text, query).map((part, i) =>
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
        <Button size="small" onClick={() => setOpen((v) => !v)} aria-expanded={open} sx={{ mt: 0.5 }}>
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
  const [uploadOverride, setUploadOverride] = useState(null);
  const [collectionDialog, setCollectionDialog] = useState({ open: false, collection: null });
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [rowMenu, setRowMenu] = useState({ anchor: null, doc: null });
  const [moveDocTarget, setMoveDocTarget] = useState(null);
  const [moveTo, setMoveTo] = useState('');

  const collectionName = (id) => (id ? (collections.find((c) => c.id === id) || {}).name || '' : 'Unsorted');
  const scopeId = selected === ALL ? undefined : selected;
  const scopeLabel = selected === ALL ? 'all documents' : selected === UNSORTED ? 'Unsorted' : collectionName(selected) || 'this collection';
  const uploadTarget = uploadOverride !== null ? uploadOverride : selected === ALL || selected === UNSORTED ? '' : selected;
  const search = useDocumentSearch(submitted, { mode, collectionId: scopeId, includeGenerated });
  const inOrigin = (d) =>
    origin === 'all' ||
    (origin === 'generated' ? d.source === 'generated' : origin === 'chat_upload' ? d.source === 'chat_upload' : d.source !== 'generated' && d.source !== 'chat_upload');
  const inScope = (d) =>
    inOrigin(d) && (selected === ALL || (selected === UNSORTED ? !d.collection_id : d.collection_id === selected));
  const scopedDocuments = documents.filter(inScope);
  const selectCollection = (id) => {
    setSelected(id);
    setUploadOverride(null);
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
  const onDrop = (e) => {
    e.preventDefault();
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
  const submitCollection = (name) =>
    collectionDialog.collection
      ? renameCollection.mutateAsync({ id: collectionDialog.collection.id, name })
      : createCollection.mutateAsync(name);
  const download = async (doc, open) => {
    setActionError('');
    const win = open ? openBlankTab() : null;
    try {
      const blob = await fetchDocumentFile(doc.id);
      if (win) showBlobInTab(win, blob);
      else saveBlob(blob, doc.filename);
    } catch (e) {
      if (win) win.close();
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

  return (
    <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
      <Box sx={{ width: '100%', maxWidth: 980, mx: 'auto', px: { xs: 2, sm: 3 }, py: { xs: 2, sm: 3 }, boxSizing: 'border-box' }}>
        <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 2 }}>
          Files here are private to you. Sparky splits them into passages it can search and cite. Supported: txt, md, markdown, rst,
          csv, pdf and docx, up to 10 MB each. Documents Sparky writes are not used as sources in its answers until you mark them reviewed, and unreviewed ones are deleted with the chat they came from. Files attached in chats are deleted with their chat unless you keep them.
        </Typography>

        <Box sx={{ display: 'flex', flexDirection: { xs: 'column', md: 'row' }, gap: { xs: 2, md: 3 }, alignItems: { md: 'flex-start' } }}>
        <CollectionsPanel
          collections={collections}
          selected={selected}
          onSelect={selectCollection}
          allCount={documents.length}
          unsortedCount={documents.filter((d) => !d.collection_id).length}
          onCreate={() => setCollectionDialog({ open: true, collection: null })}
          onRename={(c) => setCollectionDialog({ open: true, collection: c })}
          onDelete={setDeleteTarget}
        />
        <Box sx={{ flex: 1, minWidth: 0, width: '100%' }}>
        <Box
          data-testid="drop-zone"
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 1.5,
            p: { xs: 2, sm: 3 },
            mb: 2,
            textAlign: 'center',
            border: '1px dashed',
            borderColor: dragging ? 'primary.main' : 'divider',
            bgcolor: dragging ? 'surface.hover' : 'transparent',
            borderRadius: '12px',
          }}
        >
          <Typography sx={{ fontSize: 14, color: 'text.muted' }}>Drag files here, or</Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', justifyContent: 'center' }}>
            <TextField
              select
              size="small"
              label="Upload to"
              value={uploadTarget}
              onChange={(e) => setUploadOverride(e.target.value)}
              SelectProps={{ native: true }}
              InputLabelProps={{ shrink: true }}
              sx={{ minWidth: 160 }}
            >
              <option value="">Unsorted</option>
              {collections.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </TextField>
            <Button variant="contained" startIcon={<UploadIcon />} disabled={busy} onClick={() => inputRef.current && inputRef.current.click()}>
              Choose files
            </Button>
          </Box>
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

        <Box component="form" role="search" onSubmit={submitSearch} sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mb: 2 }}>
          <TextField
            size="small"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={selected === ALL ? 'Search all documents' : `Search in ${scopeLabel}`}
            inputProps={{ 'aria-label': 'Search documents', maxLength: 500 }}
            sx={{ flex: 1, minWidth: 200 }}
            InputProps={{
              endAdornment: text ? (
                <InputAdornment position="end">
                  <IconButton size="small" aria-label="Clear search" onClick={clearSearch}>
                    <ClearIcon fontSize="small" />
                  </IconButton>
                </InputAdornment>
              ) : null,
            }}
          />
          <Button type="submit" variant="outlined" startIcon={<SearchIcon />} disabled={!text.trim()}>
            Search
          </Button>
          <FormControlLabel
            sx={{ m: 0, flexBasis: '100%' }}
            control={<Checkbox size="small" checked={includeGenerated} onChange={(e) => setIncludeGenerated(e.target.checked)} />}
            label="Include unreviewed documents written by Sparky"
          />
          <ToggleButtonGroup size="small" exclusive value={mode} onChange={(e, v) => v && setMode(v)} aria-label="Search mode">
            <ToggleButton value="hybrid">Hybrid</ToggleButton>
            <ToggleButton value="vector">Meaning only</ToggleButton>
          </ToggleButtonGroup>
        </Box>

        <ToggleButtonGroup size="small" exclusive value={origin} onChange={(e, v) => v && setOrigin(v)} aria-label="Origin" sx={{ mb: 2 }}>
          <ToggleButton value="all">All</ToggleButton>
          <ToggleButton value="uploaded">Uploaded</ToggleButton>
          <ToggleButton value="generated">Written by Sparky</ToggleButton>
          <ToggleButton value="chat_upload">Chat attachments</ToggleButton>
        </ToggleButtonGroup>

        {submitted && (
          <Box component="section" aria-label="Search results" sx={{ mb: 3 }}>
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
              <Box component="ul" aria-label="Matching passages" sx={{ listStyle: 'none', m: 0, p: 0 }}>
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

        {items.length > 0 && (
          <Box component="ul" aria-label="Uploads" sx={{ listStyle: 'none', m: 0, mb: 2, p: 0 }}>
            {items.map((item) => (
              <UploadRow key={item.key} item={item} />
            ))}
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
        {!isPending && !isError && scopedDocuments.length === 0 && (
          <Box sx={{ textAlign: 'center', py: 4 }}>
            <DocIcon sx={{ fontSize: 32, color: 'text.muted' }} />
            <Typography sx={{ fontWeight: 600, mt: 1 }}>{documents.length === 0 ? 'No documents yet' : 'No documents in this collection'}</Typography>
            <Typography sx={{ fontSize: 14, color: 'text.muted' }}>Upload a file and ask Sparky about it.</Typography>
          </Box>
        )}
        {scopedDocuments.length > 0 && shownDocuments.length === 0 && !submitted && (
          <Typography sx={{ fontSize: 14, color: 'text.muted' }}>No document names match.</Typography>
        )}
        {shownDocuments.length > 0 && (
          <Box component="ul" aria-label="Documents" sx={{ listStyle: 'none', m: 0, p: 0 }}>
            {shownDocuments.map((doc) => (
              <Box
                component="li"
                key={doc.id}
                sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5, py: 1, px: 1.5, mb: 1, border: '1px solid', borderColor: 'divider', borderRadius: '10px', minWidth: 0 }}
              >
                <DocIcon sx={{ fontSize: 20, color: 'text.muted', flexShrink: 0 }} />
                <Box sx={{ minWidth: 0, flex: '1 1 220px' }}>
                  <Typography noWrap sx={{ fontSize: 14, fontWeight: 500 }}>
                    {doc.filename}
                  </Typography>
                  <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
                    {`${doc.chunks} ${doc.chunks === 1 ? 'passage' : 'passages'} · ${typeof doc.bytes === 'number' ? formatBytes(doc.bytes) : `${formatChars(doc.chars)} characters`} · ${formatUploaded(doc.uploaded_at)}`}
                  </Typography>
                </Box>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'flex-end', gap: 1, ml: 'auto' }}>
                  <OriginBadges item={doc} />
                  {selected === ALL && <Chip size="small" variant="outlined" label={collectionName(doc.collection_id || null)} />}
                  <IconButton aria-label={`Options for ${doc.filename}`} size="small" onClick={(e) => setRowMenu({ anchor: e.currentTarget, doc })}>
                    <MoreIcon fontSize="small" />
                  </IconButton>
                  <Tooltip title="Delete">
                    <IconButton aria-label={`Delete ${doc.filename}`} size="small" onClick={() => setDeleteDoc(doc)}>
                      <DeleteIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </Box>
              </Box>
            ))}
          </Box>
        )}
        </Box>
        </Box>
      </Box>

      <Menu anchorEl={rowMenu.anchor} open={Boolean(rowMenu.anchor)} onClose={() => setRowMenu({ anchor: null, doc: null })}>
        {['Open', 'Download'].map((label) => (
          <Tooltip key={label} title={rowMenu.doc && !rowMenu.doc.stored ? 'Original not kept — re-upload to enable' : ''}>
            <span>
              <MenuItem
                disabled={!rowMenu.doc || !rowMenu.doc.stored}
                onClick={() => {
                  const d = rowMenu.doc;
                  setRowMenu({ anchor: null, doc: null });
                  download(d, label === 'Open');
                }}
              >
                {label}
              </MenuItem>
            </span>
          </Tooltip>
        ))}
        {rowMenu.doc && rowMenu.doc.source === 'generated' && (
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
      </Menu>

      <Dialog open={Boolean(moveDocTarget)} onClose={() => setMoveDocTarget(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{moveDocTarget ? `Move "${moveDocTarget.filename}"` : 'Move document'}</DialogTitle>
        <DialogContent>
          <TextField select fullWidth margin="dense" label="Collection" value={moveTo} onChange={(e) => setMoveTo(e.target.value)} SelectProps={{ native: true }}>
            <option value="">Unsorted</option>
            {collections.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </TextField>
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={() => setMoveDocTarget(null)}>Cancel</Button>
          <Button variant="contained" onClick={confirmMove} disabled={moveDoc.isPending}>Move</Button>
        </DialogActions>
      </Dialog>

      <CollectionDialog
        open={collectionDialog.open}
        collection={collectionDialog.collection}
        onSubmit={submitCollection}
        onClose={() => setCollectionDialog((d) => ({ ...d, open: false }))}
      />
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={deleteTarget ? `Delete "${deleteTarget.name}"?` : 'Delete collection?'}
        message="The documents in it are not deleted: they move to Unsorted."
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
