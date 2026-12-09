import React, { useState } from 'react';
import { Box, Button, Switch, Typography } from '@mui/material';
import { Add as AddIcon, Extension as ExtensionIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminSkills, useSetAdminSkillEnabled, useDeleteAdminSkill } from '../../query/hooks/useAdminSkills';
import { formatBytes, SOURCE_LABELS } from '../../utils/skills';
import { ActionMessage, EmptyState, LoadError, Loading, PaneHeader, Pill, errorText, surfaceSx } from './adminUi';
import AddSkillDialog from '../settings/AddSkillDialog';
import EditSkillDialog from '../settings/EditSkillDialog';

/**
 * Admin → Skills: the built-in skills and the server skills (folders in SPARKY_SKILLS_DIR). The switch turns a
 * skill on or off for everyone: an off skill is gone from every user's list. Users still choose, for
 * themselves, among the skills that are on. Server skills can be added (upload, URL or written here), edited
 * and deleted; built-in skills ship with Sparky and can only be switched off.
 */
export default function AdminSkillsPane({ enabled = true }) {
  const query = useAdminSkills({ enabled });
  const setEnabled = useSetAdminSkillEnabled();
  const remove = useDeleteAdminSkill();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(null);
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);

  const { skills } = query;
  const failed = (e, fallback) => setMessage({ ok: false, text: errorText(e, fallback) });

  const handleToggle = async (skill, on) => {
    setMessage(null);
    try {
      await setEnabled.mutateAsync({ source: skill.source, name: skill.name, enabled: on });
      announce(`${skill.name} ${on ? 'on' : 'off'} for everyone`);
    } catch (e) {
      failed(e, 'Could not change the skill');
    }
  };

  const handleDelete = async () => {
    const skill = toDelete;
    if (!skill) return;
    setMessage(null);
    try {
      await remove.mutateAsync({ name: skill.name });
      announce(`${skill.name} deleted`);
    } catch (e) {
      failed(e, 'Could not delete the skill');
    }
    setToDelete(null);
  };

  const busy = setEnabled.isPending || remove.isPending;

  return (
    <Box>
      <PaneHeader
        title="Skills"
        description="Built-in skills ship with Sparky. Server skills are folders in the server's skills folder (SPARKY_SKILLS_DIR) and are on for every user as soon as you save them. Switching a skill off here removes it for everyone; users can still switch off any that remain on for themselves."
        actions={
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setAdding(true)}>
            Add server skill
          </Button>
        }
      />

      <ActionMessage message={message} onClose={() => setMessage(null)} />

      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load skills" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading skills" />
      ) : skills.length === 0 ? (
        <Box sx={surfaceSx}>
          <EmptyState icon={ExtensionIcon} title="No skills found">
            Add a server skill to make it available to everyone.
          </EmptyState>
        </Box>
      ) : (
        <Box
          component="ul"
          aria-label="Built-in and server skills"
          sx={{ listStyle: 'none', m: 0, p: 0, display: 'grid', gap: 1.5, gridTemplateColumns: { xs: '1fr', md: 'repeat(2, minmax(0, 1fr))' } }}
        >
          {skills.map((skill) => (
            <Box
              component="li"
              key={`${skill.source}/${skill.name}`}
              sx={{ ...surfaceSx, p: 2.25, display: 'flex', flexDirection: 'column', gap: 1 }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                <Typography sx={{ fontFamily: (t) => t.typography.fontFamilyMono, fontSize: 14, fontWeight: 600, overflowWrap: 'anywhere' }}>
                  {skill.name}
                </Typography>
                <Pill tone={skill.source === 'server' ? 'accent' : 'neutral'}>{SOURCE_LABELS[skill.source] || skill.source}</Pill>
                <Typography sx={{ fontSize: 12, color: 'text.muted', ml: 'auto' }}>
                  {skill.files} {skill.files === 1 ? 'file' : 'files'} ({formatBytes(skill.bytes)})
                </Typography>
              </Box>
              <Typography
                sx={{
                  fontSize: 13,
                  color: 'text.muted',
                  lineHeight: 1.5,
                  display: '-webkit-box',
                  WebkitLineClamp: 3,
                  WebkitBoxOrient: 'vertical',
                  overflow: 'hidden',
                }}
              >
                {skill.description}
              </Typography>
              {skill.overrides ? (
                <Typography sx={{ fontSize: 12, color: 'warning.main' }}>Replaces the built-in skill of the same name</Typography>
              ) : null}
              <Box
                sx={{
                  mt: 'auto',
                  pt: 1,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 1,
                  flexWrap: 'wrap',
                  borderTop: 1,
                  borderColor: 'border.default',
                }}
              >
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                  <Switch
                    size="small"
                    checked={Boolean(skill.enabled)}
                    disabled={busy}
                    onChange={(e) => handleToggle(skill, e.target.checked)}
                    slotProps={{ input: { role: 'switch', 'aria-label': `Use ${skill.name} for everyone` } }}
                  />
                  <Typography sx={{ fontSize: 12, color: 'text.muted' }}>On for everyone</Typography>
                </Box>
                {skill.source === 'server' ? (
                  <Box sx={{ display: 'flex', gap: 1 }}>
                    <Button size="small" variant="outlined" onClick={() => setEditing(skill)} disabled={busy} aria-label={`Edit ${skill.name}`}>
                      Edit
                    </Button>
                    <Button size="small" color="error" onClick={() => setToDelete(skill)} disabled={busy} aria-label={`Delete ${skill.name}`}>
                      Delete
                    </Button>
                  </Box>
                ) : null}
              </Box>
            </Box>
          ))}
        </Box>
      )}

      {adding ? <AddSkillDialog open scope="server" onClose={() => setAdding(false)} /> : null}
      <EditSkillDialog scope="server" skill={editing} onClose={() => setEditing(null)} />

      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : 'Delete skill?'}
        message="The skill folder is removed from the server for every user. Sparky stops using it from the next message."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onClose={() => setToDelete(null)}
        onConfirm={handleDelete}
      />
    </Box>
  );
}
