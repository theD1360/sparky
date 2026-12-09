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
  FormControl,
  FormControlLabel,
  FormLabel,
  Radio,
  RadioGroup,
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
import { usePreviewAdminSkill, useSaveAdminSkill } from '../../query/hooks/useAdminSkills';
import { usePreviewTeamSkill, useSaveTeamSkill } from '../../query/hooks/useTeamSharing';
import { formatBytes, SOURCE_LABELS } from '../../utils/skills';
import { SkillText, SkillFiles } from './SkillText';

const emptyFields = { name: '', description: '', body: '' };
const errorText = (e, fallback) => e.detail || e.message || fallback;

/** The "folder" label of a candidate path inside a repository or archive ('' is its root). */
const folderLabel = (c) => c || '(top level)';

/** What a save sends for what the review shows: a URL is fetched again, pinned to the commit that was read. */
function saveInput(input, review) {
  if (!input || !input.url) return input;
  return {
    url: review.pinned_url || input.url,
    ...(input.path ? { path: input.path } : {}),
    expect_ref: review.source_ref,
  };
}

/**
 * Add a skill: choose a file (.zip, .skill or SKILL.md), give a URL (a GitHub repository or folder, or a
 * direct .zip link) or write one, read the review screen, then save. Nothing is stored until Save. With
 * `scope="user"` (default) a saved skill starts off: it is switched on from the list once read. With
 * `scope="server"` (the admin page) it becomes a server skill that is on for everyone. With `scope="team"` and
 * a `teamId` it becomes that team's skill: members use it once a team manager switches it on.
 * Mount it only while it is open: it keeps its own state, so each opening starts empty.
 */
export default function AddSkillDialog({ open, onClose, onSaved, scope = 'user', teamId = null }) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const userPreview = usePreviewSkill();
  const userSave = useSaveSkill();
  const adminPreview = usePreviewAdminSkill();
  const adminSave = useSaveAdminSkill();
  const teamPreview = usePreviewTeamSkill();
  const teamSave = useSaveTeamSkill();
  const forServer = scope === 'server';
  const forTeam = scope === 'team' && Boolean(teamId);
  const preview = forServer
    ? adminPreview
    : forTeam
      ? { isPending: teamPreview.isPending, mutateAsync: (input) => teamPreview.mutateAsync({ teamId, input }) }
      : userPreview;
  const save = forServer
    ? adminSave
    : forTeam
      ? { isPending: teamSave.isPending, mutateAsync: (input) => teamSave.mutateAsync({ teamId, input }) }
      : userSave;
  const fileInput = useRef(null);
  const [tab, setTab] = useState(0); // 0 Upload, 1 From URL, 2 Write
  const [url, setUrl] = useState('');
  const [choices, setChoices] = useState(null); // folders of a URL that holds several skills
  const [chosen, setChosen] = useState('');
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
      setChoices(null);
    } catch (e) {
      const candidates = e && e.data && Array.isArray(e.data.candidates) ? e.data.candidates : null;
      setChoices(candidates);
      setChosen(candidates && candidates.length ? candidates[0] : '');
      setError(errorText(e, 'Could not read the skill'));
    }
  };

  const handleUrl = () => runPreview({ url: url.trim() });
  const handleUrlEnter = (e) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing || busy || !url.trim()) return;
    e.preventDefault();
    if (choices && choices.length) handleChoice();
    else handleUrl();
  };
  const handleChoice = () => runPreview({ url: url.trim(), path: chosen });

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
      const saved = await save.mutateAsync(saveInput(input, review));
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
              <Alert severity="error">
                {forServer
                  ? `There is already a server skill named ${review.name}. Delete or edit that one, or rename this one.`
                  : `You already have a skill named ${review.name}. Delete or edit that one, or rename this one.`}
              </Alert>
            ) : null}
            {review.replaces && !blocked ? (
              <Alert severity="info">
                {forServer
                  ? `This replaces the ${SOURCE_LABELS[review.replaces].toLowerCase()} skill of the same name for everyone.`
                  : `Once switched on, this replaces the ${SOURCE_LABELS[review.replaces].toLowerCase()} skill of the same name for you.`}
              </Alert>
            ) : null}
            {review.source === 'url' && review.source_ref ? (
              <Typography sx={{ fontSize: 13, color: 'text.muted', overflowWrap: 'anywhere' }}>Fetched from {review.source_ref}</Typography>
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
              {forServer
                ? 'A skill is instructions written by someone else. Read it before you save it: once saved it is on for every user, and Sparky follows it like a message the user wrote. It cannot add tools.'
                : 'A skill is instructions written by someone else. Read it before you switch it on: Sparky follows it like a message you wrote. It cannot add tools.'}
            </Typography>
          </Stack>
        ) : (
          <Box sx={{ pt: 0.5 }}>
            <Tabs value={tab} onChange={(e, v) => setTab(v)} aria-label="How to add a skill" sx={{ borderBottom: 1, borderColor: 'border.default' }}>
              <Tab label="Upload" />
              <Tab label="From URL" />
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
            ) : tab === 1 ? (
              <Stack spacing={1.5} sx={{ pt: 2 }}>
                <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
                  Paste a GitHub repository or folder link, or a direct link to a .zip or .skill file. Sparky fetches it once so you can read it first, and never
                  updates it by itself.
                </Typography>
                <TextField
                  label="URL"
                  type="url"
                  value={url}
                  onChange={(e) => {
                    setUrl(e.target.value);
                    setChoices(null);
                  }}
                  onKeyDown={handleUrlEnter}
                  placeholder="https://github.com/owner/repo"
                  helperText="Public https addresses only."
                  slotProps={{ htmlInput: { autoCapitalize: 'none', spellCheck: false } }}
                />
                {choices && choices.length > 0 ? (
                  <FormControl>
                    <FormLabel id="skill-folder-label">Which skill?</FormLabel>
                    <RadioGroup aria-labelledby="skill-folder-label" value={chosen} onChange={(e) => setChosen(e.target.value)}>
                      {choices.map((c) => (
                        <FormControlLabel
                          key={c || 'root'}
                          value={c}
                          control={<Radio />}
                          label={<span style={{ fontFamily: 'var(--sp-font-mono)', fontSize: 13 }}>{folderLabel(c)}</span>}
                        />
                      ))}
                    </RadioGroup>
                  </FormControl>
                ) : null}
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
              {save.isPending ? 'Saving…' : forServer ? 'Save for everyone' : forTeam ? 'Save for the team, switched off' : 'Save, switched off'}
            </Button>
          </>
        ) : (
          <>
            <Button variant="outlined" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            {tab === 1 ? (
              <Button
                variant="contained"
                onClick={choices && choices.length ? handleChoice : handleUrl}
                disabled={busy || !url.trim()}
                startIcon={preview.isPending ? <CircularProgress size={16} /> : null}
              >
                {preview.isPending ? 'Fetching…' : choices && choices.length ? 'Review this skill' : 'Fetch and review'}
              </Button>
            ) : null}
            {tab === 2 ? (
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
