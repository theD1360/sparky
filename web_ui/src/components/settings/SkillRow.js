import React, { useState } from 'react';
import { Alert, Box, Button, ButtonBase, CircularProgress, Collapse, Switch, Typography } from '@mui/material';
import { ExpandMore as ExpandMoreIcon } from '@mui/icons-material';
import { useSkill } from '../../query/hooks/useSkills';
import { originLabel, skillNote } from '../../utils/skills';
import { SkillText, SkillFiles } from './SkillText';

/**
 * One skill: name, description, where it came from and an on/off switch. Click the row to read its
 * SKILL.md and files. Your own skills also get Edit and Delete.
 */
export default function SkillRow({ skill, all, busy = false, onToggle, onEdit, onDelete }) {
  const [open, setOpen] = useState(false);
  const detail = useSkill(skill.source, skill.name, { enabled: open });
  const note = skillNote(skill, all);
  const mine = skill.source === 'user';
  const detailId = React.useId();

  return (
    <Box sx={{ borderBottom: 1, borderColor: 'border.default' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        <ButtonBase
          aria-expanded={open}
          aria-controls={open ? detailId : undefined}
          aria-label={`${skill.name}, ${open ? 'hide' : 'show'} instructions`}
          onClick={() => setOpen((v) => !v)}
          sx={{
            display: 'flex',
            alignItems: 'flex-start',
            gap: 1.5,
            flex: 1,
            minWidth: 0,
            py: 1.5,
            px: 0.5,
            borderRadius: 1,
            textAlign: 'left',
            '&:hover': { bgcolor: 'surface.hover' },
            '&.Mui-focusVisible': { outline: 2, outlineStyle: 'solid', outlineColor: 'text.primary' },
          }}
        >
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography sx={{ fontSize: 15, fontWeight: 500, lineHeight: 1.4, fontFamily: 'var(--sp-font-mono)' }} noWrap>
              {skill.name}
            </Typography>
            <Typography
              sx={{
                fontSize: 13,
                color: 'text.muted',
                lineHeight: 1.45,
                display: '-webkit-box',
                WebkitLineClamp: open ? 'none' : 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }}
            >
              {skill.description}
            </Typography>
            <Typography sx={{ fontSize: 12, color: 'text.muted', mt: 0.25 }}>{originLabel(skill)}</Typography>
            {note ? <Typography sx={{ fontSize: 12, color: 'warning.main', mt: 0.25 }}>{note}</Typography> : null}
          </Box>
          <ExpandMoreIcon
            fontSize="small"
            sx={{ mt: 0.5, color: 'text.muted', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 150ms' }}
          />
        </ButtonBase>
        <Switch
          checked={Boolean(skill.enabled)}
          disabled={busy}
          onChange={(e) => onToggle(skill, e.target.checked)}
          slotProps={{ input: { role: 'switch', 'aria-label': `Use ${skill.name}` } }}
        />
      </Box>
      <Collapse in={open} unmountOnExit>
        <Box id={detailId} sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, pb: 2, px: 0.5 }}>
          {detail.isLoading ? (
            <CircularProgress size={22} aria-label="Loading skill" />
          ) : detail.isError ? (
            <Alert severity="error">{detail.error?.message || 'Failed to load the skill'}</Alert>
          ) : detail.data ? (
            <>
              <SkillText text={detail.data.skill_md} />
              <Box>
                <Typography sx={{ fontSize: 12, color: 'text.muted', pb: 0.5 }}>
                  {detail.data.file_list.length === 1 ? '1 file' : `${detail.data.file_list.length} files`}
                </Typography>
                <SkillFiles files={detail.data.file_list} />
              </Box>
              {mine ? (
                <Box sx={{ display: 'flex', gap: 1 }}>
                  <Button size="small" variant="outlined" onClick={() => onEdit(skill)} disabled={busy}>
                    Edit
                  </Button>
                  <Button size="small" color="error" onClick={() => onDelete(skill)} disabled={busy}>
                    Delete
                  </Button>
                </Box>
              ) : null}
            </>
          ) : null}
        </Box>
      </Collapse>
    </Box>
  );
}
