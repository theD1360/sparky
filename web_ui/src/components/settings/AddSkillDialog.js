import React, { useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
  useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { Upload as UploadIcon } from '@mui/icons-material';
import { usePreviewSkill, useSaveSkill } from '../../query/hooks/useSkills';
import { formatBytes, SOURCE_LABELS } from '../../utils/skills';
import { SkillText, SkillFiles } from './SkillText';

const emptyFields = { name: '', description: '', body: '' };
const errorText = (e, fallback) => e.detail || e.message || fallback;

/**
 * Add a skill: choose a file (.zip, .skill or SKILL.md) or write one, read the review screen, then save.
 * Nothing is stored until Save, and a saved skill starts off: it is switched on from the list once read.
 * Mount it only while it is open: it keeps its own state, so each opening starts empty.
 */
export default function AddSkillDialog({ open, onClose, onSaved }) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const preview = usePreviewSkill();
  const save = useSaveSkill();
  const fileInput = useRef(null);
  const [tab, setTab] = useState(0); // 0 Upload, 1 Write
  const [fields, setFields] = useState(emptyFields);
  const [input, setInput] = useState(null); // what the review shows: { file } or the editor's fields
  const [review, setReview] = useState(null); // the server's preview of `input`
  const [error, setError] = useState('');

  const runPreview = async (next) => {
    setError('');
    try {
      const result = await preview.mutateAsync(next);
      setInput(next);
      setReview(result);
    } catch (e) {
      setError(errorText(e, 'Could not read the skill'));
    }
  };

  const handleFile = (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (file) runPreview({ file });
  };

  const setField = (key) => (e) => setFields((f) => ({ ...f, [key]: e.target.value }));
  const writable = fields.name.trim() && fields.description.trim();

  const handleSave = async () => {
    setError('');
    try {
      const saved = await save.mutateAsync(input);
      if (onSaved) onSaved(saved);
      onClose();
    } catch (e) {
      setError(errorText(e, 'Could not save the skill'));
    }
  };

  const busy = preview.isPending || save.isPending;
  const blocked = review && review.exists;

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="md" fullScreen={fullScreen} aria-labelledby="add-skill-title">
      <DialogTitle id="add-skill-title">{review ? `Review ${review.name}` : 'Add skill'}</DialogTitle>
      <DialogContent>
        {review ? (
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Box>
              <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Name</Typography>
              <Typography sx={{ fontFamily: 'var(--sp-font-mono)', fontSize: 15 }}>{review.name}</Typography>
            </Box>
            <Box>
              <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Description (what Sparky reads to decide when to use it)</Typography>
              <Typography sx={{ fontSize: 14, lineHeight: 1.5 }}>{review.description}</Typography>
            </Box>
            {blocked ? (
              <Alert severity="error">You already have a skill named {review.name}. Delete or edit that one, or rename this one.</Alert>
            ) : null}
            {review.replaces && !blocked ? (
              <Alert severity="info">
                Once switched on, this replaces the {SOURCE_LABELS[review.replaces].toLowerCase()} skill of the same name for you.
              </Alert>
            ) : null}
            {review.warnings && review.warnings.length > 0 ? (
              <Alert severity="warning">
                <Box component="ul" sx={{ m: 0, pl: 2 }}>
                  {review.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </Box>
              </Alert>
            ) : null}
            <Box>
              <Typography sx={{ fontSize: 13, color: 'text.muted', pb: 0.5 }}>SKILL.md</Typography>
              <SkillText text={review.skill_md} maxHeight={320} />
            </Box>
            <Box>
              <Typography sx={{ fontSize: 13, color: 'text.muted', pb: 0.5 }}>
                {review.files.length === 1 ? '1 file' : `${review.files.length} files`}, {formatBytes(review.total_bytes)}
              </Typography>
              <SkillFiles files={review.files} />
            </Box>
            <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
              A skill is instructions written by someone else. Read it before you switch it on: Sparky follows it like a message you wrote. It cannot add
              tools.
            </Typography>
          </Stack>
        ) : (
          <Box sx={{ pt: 0.5 }}>
            <Tabs value={tab} onChange={(e, v) => setTab(v)} aria-label="How to add a skill" sx={{ borderBottom: 1, borderColor: 'border.default' }}>
              <Tab label="Upload" />
              <Tab label="Write" />
            </Tabs>
            {tab === 0 ? (
              <Stack spacing={1.5} sx={{ pt: 2, alignItems: 'flex-start' }}>
                <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
                  Choose a .zip or .skill file with one skill folder in it, or a single SKILL.md file. You can read it before it is saved.
                </Typography>
                <input
                  ref={fileInput}
                  type="file"
                  accept=".zip,.skill,.md,text/markdown"
                  onChange={handleFile}
                  aria-label="Skill file"
                  hidden
                />
                <Button
                  variant="outlined"
                  startIcon={preview.isPending ? <CircularProgress size={16} /> : <UploadIcon />}
                  disabled={busy}
                  onClick={() => fileInput.current && fileInput.current.click()}
                >
                  Choose file
                </Button>
              </Stack>
            ) : (
              <Stack spacing={2} sx={{ pt: 2 }}>
                <TextField
                  label="Name"
                  required
                  value={fields.name}
                  onChange={setField('name')}
                  helperText="Lowercase letters, digits and hyphens, e.g. pdf-forms. You use it as /pdf-forms."
                />
                <TextField
                  label="Description"
                  required
                  multiline
                  minRows={2}
                  value={fields.description}
                  onChange={setField('description')}
                  helperText="What the skill does and when to use it. Sparky reads this to decide when it applies."
                />
                <TextField
                  label="Instructions"
                  multiline
                  minRows={8}
                  value={fields.body}
                  onChange={setField('body')}
                  helperText="Markdown. The steps Sparky should follow."
                  slotProps={{ input: { sx: { fontFamily: 'var(--sp-font-mono)', fontSize: 13 } } }}
                />
              </Stack>
            )}
          </Box>
        )}
        <Box aria-live="polite">
          {error ? (
            <Alert severity="error" sx={{ mt: 2 }}>
              {error}
            </Alert>
          ) : null}
        </Box>
      </DialogContent>
      <DialogActions>
        {review ? (
          <>
            <Button variant="outlined" onClick={() => { setReview(null); setInput(null); setError(''); }} disabled={busy}>
              Back
            </Button>
            <Button variant="contained" onClick={handleSave} disabled={busy || blocked}>
              {save.isPending ? 'Saving…' : 'Save, switched off'}
            </Button>
          </>
        ) : (
          <>
            <Button variant="outlined" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            {tab === 1 ? (
              <Button variant="contained" onClick={() => runPreview(fields)} disabled={busy || !writable}>
                {preview.isPending ? 'Checking…' : 'Review'}
              </Button>
            ) : null}
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
