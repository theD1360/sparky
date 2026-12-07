import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box,
  ButtonBase,
  CircularProgress,
  Collapse,
  Dialog,
  DialogContent,
  DialogTitle,
  IconButton,
  Menu,
  MenuItem,
  Tooltip,
} from '@mui/material';
import {
  Close as CloseIcon,
  ErrorOutline as ErrorIcon,
  ExpandMore as ExpandMoreIcon,
  ImageOutlined as ImageIcon,
  MoreVert as MoreIcon,
} from '@mui/icons-material';
import { fetchDocumentFile, fetchFileThumbnail } from '../../services/api';
import { saveBlob } from '../../utils/documents';
import { DESCRIPTION_LABEL, formatBytes, isImageAttachment, isLegacyFileId } from '../../utils/attachments';
import FileTile, { extOf } from '../documents/FileTile';
import KeepDialog from '../documents/KeepDialog';
import { announce } from './announce';

/** An object URL of an attachment's thumbnail (fetched with the bearer header), or null until it arrives. */
export function useFileThumbnail(fileId, enabled) {
  const [url, setUrl] = useState(null);
  useEffect(() => {
    if (!fileId || !enabled) {
      setUrl(null);
      return undefined;
    }
    let cancelled = false;
    let made = null;
    fetchFileThumbnail(fileId)
      .then((blob) => {
        if (cancelled) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      if (made) URL.revokeObjectURL(made);
    };
  }, [fileId, enabled]);
  return url;
}

/** Round thumbnail for an image attachment, a fallback node otherwise or until it loads. */
export function AttachmentThumb({ file, size = 28, fallback = null }) {
  const url = useFileThumbnail(file.file_id, Boolean(file.file_id) && isImageAttachment(file));
  if (!url) return fallback;
  return <Box component="img" src={url} alt="" sx={{ width: size, height: size, borderRadius: '50%', objectFit: 'cover', flexShrink: 0 }} />;
}

/** The model's description of an image, always labelled as possibly wrong. Nothing without a description. */
export function AttachmentDescription({ description, sx }) {
  if (!description) return null;
  return (
    <Box sx={{ fontSize: 12, color: 'text.muted', ...sx }}>
      <Box component="span" sx={{ fontWeight: 600 }}>{DESCRIPTION_LABEL}</Box>
      <Box component="div">{description}</Box>
    </Box>
  );
}

const overlayBtnSx = {
  width: 22,
  height: 22,
  bgcolor: 'background.paper',
  color: 'text.secondary',
  opacity: 0.92,
  border: '1px solid',
  borderColor: 'border.default',
  '&:hover': { bgcolor: 'surface.hover' },
};

/**
 * Menu of an uploaded attachment: View description, Keep in library (or "Kept in library"), Open (the
 * in-app viewer), Download. Not shown for legacy `file:` ids, which are not documents.
 */
export function AttachmentMenu({ file, onViewDescription, overlay = false }) {
  const navigate = useNavigate();
  const [anchor, setAnchor] = useState(null);
  const [keepOpen, setKeepOpen] = useState(false);
  const [kept, setKept] = useState(file.kept === true);
  if (!file.file_id || isLegacyFileId(file.file_id)) return null;
  const close = () => setAnchor(null);
  const download = async () => {
    try {
      const blob = await fetchDocumentFile(file.file_id);
      saveBlob(blob, file.name);
    } catch (e) {
      announce((e && (e.detail || e.message)) || `Could not download ${file.name}.`);
    }
  };
  return (
    <>
      <IconButton
        size="small"
        aria-label={`Options for ${file.name}`}
        onClick={(e) => setAnchor(e.currentTarget)}
        sx={overlay ? overlayBtnSx : { width: 28, height: 28 }}
      >
        <MoreIcon sx={{ fontSize: overlay ? 14 : 16 }} />
      </IconButton>
      <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={close}>
        {file.description && onViewDescription && (
          <MenuItem onClick={() => { close(); onViewDescription(); }}>View description</MenuItem>
        )}
        {kept ? (
          <MenuItem disabled>Kept in library</MenuItem>
        ) : (
          <MenuItem onClick={() => { close(); setKeepOpen(true); }}>Keep in library</MenuItem>
        )}
        <MenuItem onClick={() => { close(); navigate(`/documents/${encodeURIComponent(file.file_id)}`); }}>Open</MenuItem>
        <MenuItem onClick={() => { close(); download(); }}>Download</MenuItem>
      </Menu>
      {keepOpen && (
        <KeepDialog
          open
          documentId={file.file_id}
          filename={file.name}
          onClose={() => setKeepOpen(false)}
          onKept={() => {
            setKept(true);
            announce(`${file.name} kept in library`);
          }}
        />
      )}
    </>
  );
}

/**
 * Lightbox for an attachment: the full image (original fetched as a blob, thumbnail as fallback) with a
 * collapsible, labelled model description. For non-images it is a small dialog with the description only.
 */
export function AttachmentPreview({ file, open, onClose, thumbUrl, descriptionOpen = false }) {
  const isImage = isImageAttachment(file);
  const [original, setOriginal] = useState(null);
  const [expanded, setExpanded] = useState(descriptionOpen);
  useEffect(() => {
    if (open) setExpanded(descriptionOpen);
  }, [open, descriptionOpen]);
  useEffect(() => {
    if (!open || !isImage || !file.file_id || isLegacyFileId(file.file_id)) return undefined;
    let cancelled = false;
    let made = null;
    Promise.resolve(fetchDocumentFile(file.file_id))
      .then((blob) => {
        if (cancelled || !blob) return;
        made = URL.createObjectURL(blob);
        setOriginal(made);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      if (made) URL.revokeObjectURL(made);
      setOriginal(null);
    };
  }, [open, isImage, file.file_id]);
  const src = original || thumbUrl;
  const titleId = `attachment-preview-${String(file.file_id || file.name).replace(/[^A-Za-z0-9_-]/g, '')}`;
  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby={titleId}>
      <DialogTitle id={titleId} sx={{ display: 'flex', alignItems: 'center', gap: 1, pr: 1 }}>
        <Box component="span" sx={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 16 }}>
          {file.name}
        </Box>
        <IconButton size="small" aria-label="Close preview" onClick={onClose}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        {isImage && src && (
          <Box component="img" src={src} alt={file.name} sx={{ maxWidth: '100%', maxHeight: '65vh', objectFit: 'contain', alignSelf: 'center', borderRadius: '10px' }} />
        )}
        {file.description && (
          <Box>
            {isImage ? (
              <ButtonBase
                onClick={() => setExpanded((v) => !v)}
                aria-expanded={expanded}
                sx={{ display: 'flex', alignItems: 'center', gap: 0.5, fontSize: 12.5, fontWeight: 600, color: 'text.muted' }}
              >
                {DESCRIPTION_LABEL}
                <ExpandMoreIcon sx={{ fontSize: 18, transform: expanded ? 'rotate(180deg)' : 'none', transition: 'transform 150ms' }} />
              </ButtonBase>
            ) : (
              <Box sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.muted' }}>{DESCRIPTION_LABEL}</Box>
            )}
            <Collapse in={isImage ? expanded : true} unmountOnExit>
              <Box sx={{ mt: 0.75, fontSize: 13.5, color: 'text.secondary', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{file.description}</Box>
            </Collapse>
          </Box>
        )}
      </DialogContent>
    </Dialog>
  );
}

const hoverReveal = {
  opacity: 0,
  transition: 'opacity 120ms',
  '@media (hover: none)': { opacity: 1 },
};

/**
 * One attachment as a card. Images: a thumbnail tile that opens a lightbox. Other files: a compact card
 * with a file-type tile, name and meta line. `variant="composer"` adds a remove button and the
 * uploading / failed states.
 */
export function AttachmentCard({ file, variant = 'message', onRemove }) {
  const composer = variant === 'composer';
  const failed = Boolean(file.error);
  const uploading = Boolean(file.uploading);
  const ready = !uploading && !failed;
  const isImage = isImageAttachment(file);
  const thumb = useFileThumbnail(file.file_id, ready && Boolean(file.file_id) && isImage);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [descOpen, setDescOpen] = useState(false);
  const hasDesc = ready && Boolean(file.description);
  const openPreview = (withDescription) => {
    setDescOpen(withDescription);
    setPreviewOpen(true);
  };
  const preview = (isImage || hasDesc) && (
    <AttachmentPreview file={file} open={previewOpen} onClose={() => setPreviewOpen(false)} thumbUrl={thumb} descriptionOpen={descOpen} />
  );
  const menu = ready && (
    <AttachmentMenu file={file} overlay={isImage} onViewDescription={hasDesc ? () => openPreview(true) : undefined} />
  );
  const removeBtn = composer && (
    <IconButton
      size="small"
      aria-label={`Remove ${file.name}`}
      onClick={() => onRemove(file.id)}
      sx={isImage ? overlayBtnSx : { width: 28, height: 28 }}
    >
      <CloseIcon sx={{ fontSize: isImage ? 14 : 16 }} />
    </IconButton>
  );
  const spinner = uploading && (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <CircularProgress size={20} thickness={5} aria-label="Uploading" />
    </Box>
  );
  const borderColor = failed ? 'error.main' : composer ? 'border.strong' : 'border.default';

  if (isImage) {
    const w = composer ? 64 : { xs: 120, sm: 160 };
    const h = composer ? 64 : { xs: 90, sm: 120 };
    const tileSx = {
      width: '100%',
      height: '100%',
      borderRadius: '10px',
      overflow: 'hidden',
      border: '1px solid',
      borderColor,
      bgcolor: 'surface.hover',
      color: failed ? 'error.main' : 'text.muted',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
    };
    const inner = (
      <>
        {thumb && ready ? (
          <Box component="img" src={thumb} alt="" sx={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
        ) : failed ? (
          <>
            <ErrorIcon sx={{ fontSize: 22 }} />
            <Box component="span" sx={visuallyHidden}>{`${file.name} (failed)`}</Box>
          </>
        ) : (
          <ImageIcon sx={{ fontSize: 24 }} />
        )}
      </>
    );
    const tile = ready ? (
      <ButtonBase aria-label={`Preview ${file.name}`} onClick={() => openPreview(false)} sx={{ ...tileSx, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 1 } }}>
        {inner}
      </ButtonBase>
    ) : (
      <Box sx={{ ...tileSx, opacity: uploading ? 0.5 : 1 }}>{uploading && <Box component="span" sx={visuallyHidden}>{file.name}</Box>}{inner}</Box>
    );
    const body = (
      <Box
        sx={{
          position: 'relative',
          width: w,
          height: h,
          flexShrink: 0,
          '&:hover .att-hover, &:focus-within .att-hover': { opacity: 1 },
        }}
      >
        {failed ? <Tooltip title={file.error}>{tile}</Tooltip> : tile}
        {spinner}
        {menu && <Box className="att-hover" sx={{ position: 'absolute', right: 4, ...(composer ? { bottom: 4 } : { top: 4 }), ...hoverReveal }}>{menu}</Box>}
        {removeBtn && <Box sx={{ position: 'absolute', top: 4, right: 4 }}>{removeBtn}</Box>}
      </Box>
    );
    if (composer) return <>{body}{preview}</>;
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.5, maxWidth: w }}>
        {body}
        <Box component="span" title={file.name} sx={{ fontSize: 11.5, color: 'text.muted', maxWidth: w, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {file.name}
        </Box>
        {preview}
      </Box>
    );
  }

  const meta = [extOf(file.name), formatBytes(file.size)].filter(Boolean).join(' · ');
  const card = (
    <Box
      sx={{
        position: 'relative',
        display: 'flex',
        alignItems: 'center',
        gap: 1,
        width: 220,
        maxWidth: '100%',
        height: 52,
        flexShrink: 0,
        boxSizing: 'border-box',
        pl: 1,
        pr: 0.5,
        border: '1px solid',
        borderColor,
        borderRadius: '10px',
        bgcolor: 'surface.hover',
        color: failed ? 'error.main' : 'text.secondary',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flex: 1, minWidth: 0, opacity: uploading ? 0.5 : 1 }}>
        {failed ? <ErrorIcon sx={{ fontSize: 22, flexShrink: 0 }} /> : <FileTile name={file.name} />}
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Box title={file.name} sx={{ fontSize: 13, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {file.name}
            {failed ? ' (failed)' : ''}
          </Box>
          {meta && !failed && (
            <Box sx={{ fontSize: 11.5, color: 'text.muted', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{meta}</Box>
          )}
        </Box>
      </Box>
      {spinner}
      {menu}
      {removeBtn}
      {preview}
    </Box>
  );
  return failed ? <Tooltip title={file.error}>{card}</Tooltip> : card;
}

const visuallyHidden = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
};
