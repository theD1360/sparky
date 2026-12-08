import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Typography, useMediaQuery } from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { usePreviewSkill, useUpdateSkill } from '../../query/hooks/useSkills';
import { formatBytes, splitSourceRef } from '../../utils/skills';
import { SkillText, SkillFiles } from './SkillText';

const errorText = (e, fallback) => e.detail || e.message || fallback;

/**
 * "Check for update" for a skill imported from a URL. It fetches the URL again (a new commit for GitHub), and
 * when what it serves is not the version you have it shows the review screen. Replacing keeps nothing of the old
 * text and switches the skill OFF, so the new version is read before it is used. Nothing updates by itself.
 * `skill` is the list item; mount the dialog only while it is open (it checks once, on mount).
 */
export default function UpdateSkillDialog({ skill, onClose }) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const preview = usePreviewSkill();
  const update = useUpdateSkill();
  const [review, setReview] = useState(null);
  const [error, setError] = useState('');
  const started = useRef(false);

  const current = splitSourceRef(skill.source_ref);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    preview
      .mutateAsync({ url: current.url })
      .then(setReview)
      .catch((e) => setError(errorText(e, 'Could not check for an update')));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const latest = review ? splitSourceRef(review.source_ref) : null;
  const same = Boolean(review && latest.version && latest.version === current.version);
  const otherName = Boolean(review && review.name !== skill.name);

  const handleReplace = async () => {
    setError('');
    try {
      await update.mutateAsync({ name: skill.name, body: { url: review.pinned_url || current.url, expect_ref: review.source_ref } });
      onClose();
    } catch (e) {
      setError(errorText(e, 'Could not update the skill'));
    }
  };

  const checking = preview.isPending;

  return (
    <Dialog open onClose={update.isPending ? undefined : onClose} fullWidth maxWidth="md" fullScreen={fullScreen} aria-labelledby="update-skill-title">
      <DialogTitle id="update-skill-title">{`Check ${skill.name} for an update`}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography sx={{ fontSize: 13, color: 'text.muted', overflowWrap: 'anywhere' }}>
            Imported from {current.url}
            {current.version ? ` (${current.version})` : ''}
          </Typography>
          {checking ? (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 2 }}>
              <CircularProgress size={22} aria-label="Checking for an update" />
              <Typography sx={{ fontSize: 14 }}>Fetching the latest version…</Typography>
            </Box>
          ) : null}
          {review && same ? <Alert severity="success">You have the latest version ({latest.version}).</Alert> : null}
          {review && !same ? (
            <>
              <Alert severity={otherName ? 'error' : 'info'}>
                {otherName
                  ? `That address now serves a skill named ${review.name}, not ${skill.name}, so it cannot replace this one.`
                  : `A different version is available${latest.version ? ` (${latest.version})` : ''}. Read it below. Replacing switches ${skill.name} off until you turn it back on.`}
              </Alert>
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
            </>
          ) : null}
          <Box aria-live="polite">{error ? <Alert severity="error">{error}</Alert> : null}</Box>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={onClose} disabled={update.isPending}>
          {review && !same && !otherName ? 'Keep my version' : 'Close'}
        </Button>
        {review && !same && !otherName ? (
          <Button variant="contained" onClick={handleReplace} disabled={update.isPending}>
            {update.isPending ? 'Replacing…' : 'Replace, switched off'}
          </Button>
        ) : null}
      </DialogActions>
    </Dialog>
  );
}
