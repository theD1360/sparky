import React, { useEffect, useState } from 'react';
import { Box, IconButton, Menu, MenuItem } from '@mui/material';
import { MoreVert as MoreIcon } from '@mui/icons-material';
import { fetchDocumentFile, fetchFileThumbnail } from '../../services/api';
import { openBlankTab, saveBlob, showBlobInTab } from '../../utils/documents';
import { DESCRIPTION_LABEL, isImageAttachment, isLegacyFileId } from '../../utils/attachments';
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

/**
 * Menu of an uploaded attachment: Keep in library (or "Kept in library"), Open, Download. Not shown for
 * legacy `file:` ids, which are not documents.
 */
export function AttachmentMenu({ file }) {
  const [anchor, setAnchor] = useState(null);
  const [keepOpen, setKeepOpen] = useState(false);
  const [kept, setKept] = useState(file.kept === true);
  if (!file.file_id || isLegacyFileId(file.file_id)) return null;
  const close = () => setAnchor(null);
  const fetchOriginal = async (open) => {
    const win = open ? openBlankTab() : null;
    try {
      const blob = await fetchDocumentFile(file.file_id);
      if (win) showBlobInTab(win, blob);
      else saveBlob(blob, file.name);
    } catch (e) {
      if (win) win.close();
      announce((e && (e.detail || e.message)) || `Could not download ${file.name}.`);
    }
  };
  return (
    <>
      <IconButton size="small" aria-label={`Options for ${file.name}`} onClick={(e) => setAnchor(e.currentTarget)} sx={{ width: 28, height: 28 }}>
        <MoreIcon sx={{ fontSize: 16 }} />
      </IconButton>
      <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={close}>
        {kept ? (
          <MenuItem disabled>Kept in library</MenuItem>
        ) : (
          <MenuItem onClick={() => { close(); setKeepOpen(true); }}>Keep in library</MenuItem>
        )}
        <MenuItem onClick={() => { close(); fetchOriginal(true); }}>Open</MenuItem>
        <MenuItem onClick={() => { close(); fetchOriginal(false); }}>Download</MenuItem>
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
