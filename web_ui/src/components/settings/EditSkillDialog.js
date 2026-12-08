import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
  Typography,
  useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { useSkill, useUpdateSkill } from '../../query/hooks/useSkills';
import { useAdminSkill, useUpdateAdminSkill } from '../../query/hooks/useAdminSkills';

/**
 * Edit one of your skills (`scope="user"`) or a server skill (`scope="server"`, admin page): the whole
 * SKILL.md (frontmatter and instructions). The name cannot change.
 */
export default function EditSkillDialog({ skill, onClose, scope = 'user' }) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const open = Boolean(skill);
  const forServer = scope === 'server';
  const name = skill ? skill.name : '';
  const userDetail = useSkill('user', name, { enabled: open && !forServer });
  const adminDetail = useAdminSkill('server', name, { enabled: open && forServer });
  const detail = forServer ? adminDetail : userDetail;
  const userUpdate = useUpdateSkill();
  const adminUpdate = useUpdateAdminSkill();
  const update = forServer ? adminUpdate : userUpdate;
  const [text, setText] = useState('');
  const [error, setError] = useState('');

  const loaded = detail.data ? detail.data.skill_md : null;
  useEffect(() => {
    if (loaded !== null) setText(loaded);
    setError('');
  }, [loaded, skill]);

  const handleSave = async () => {
    setError('');
    try {
      await update.mutateAsync({ name: skill.name, body: { skill_md: text } });
      onClose();
    } catch (e) {
      setError(e.detail || e.message || 'Could not save the skill');
    }
  };

  return (
    <Dialog open={open} onClose={update.isPending ? undefined : onClose} fullWidth maxWidth="md" fullScreen={fullScreen} aria-labelledby="edit-skill-title">
      <DialogTitle id="edit-skill-title">{skill ? `Edit ${skill.name}` : 'Edit skill'}</DialogTitle>
      <DialogContent>
        {detail.isLoading ? (
          <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
            <CircularProgress size={28} aria-label="Loading skill" />
          </Box>
        ) : detail.isError ? (
          <Alert severity="error">{detail.error?.message || 'Failed to load the skill'}</Alert>
        ) : (
          <Box sx={{ pt: 1 }}>
            <Typography sx={{ fontSize: 13, color: 'text.muted', pb: 1 }}>
              The name in the frontmatter must stay the same. Other files of the skill are kept.
            </Typography>
            <TextField
              label="SKILL.md"
              multiline
              minRows={14}
              fullWidth
              value={text}
              onChange={(e) => setText(e.target.value)}
              slotProps={{ input: { sx: { fontFamily: 'var(--sp-font-mono)', fontSize: 13 } } }}
            />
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
        <Button variant="outlined" onClick={onClose} disabled={update.isPending}>
          Cancel
        </Button>
        <Button variant="contained" onClick={handleSave} disabled={update.isPending || loaded === null || !text.trim()}>
          {update.isPending ? 'Saving…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
