import React, { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAdminSkills, useSetAdminSkillEnabled, useDeleteAdminSkill } from '../../query/hooks/useAdminSkills';
import { formatBytes, SOURCE_LABELS } from '../../utils/skills';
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
  const failed = (e, fallback) => setMessage({ ok: false, text: e.detail || e.message || fallback });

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
      <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 2, flexWrap: 'wrap', mb: 2 }}>
        <Box sx={{ maxWidth: 640 }}>
          <Typography component="h2" sx={{ fontSize: 18, fontWeight: 600 }}>
            Skills
          </Typography>
          <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 0.5 }}>
            Built-in skills ship with Sparky. Server skills are folders in the server's skills folder (SPARKY_SKILLS_DIR) and are on for every user as soon as
            you save them. Switching a skill off here removes it for everyone; users can still switch off any that remain on for themselves.
          </Typography>
        </Box>
        <Button variant="contained" startIcon={<AddIcon />} onClick={() => setAdding(true)}>
          Add server skill
        </Button>
      </Box>

      <Box aria-live="polite">
        {message ? (
          <Alert severity={message.ok ? 'success' : 'error'} onClose={() => setMessage(null)} sx={{ mb: 2 }}>
            {message.text}
          </Alert>
        ) : null}
      </Box>

      {query.isError && query.data === undefined ? (
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => query.refetch()}>Retry</Button>}>
          {query.error?.message || 'Failed to load skills'}
        </Alert>
      ) : query.isLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress size={32} aria-label="Loading skills" />
        </Box>
      ) : (
        <TableContainer>
          <Table sx={{ minWidth: 640 }} aria-label="Built-in and server skills">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Source</TableCell>
                <TableCell>Files</TableCell>
                <TableCell>On for everyone</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {skills.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={5}>No skills found.</TableCell>
                </TableRow>
              ) : (
                skills.map((skill) => (
                  <TableRow key={`${skill.source}/${skill.name}`}>
                    <TableCell sx={{ maxWidth: 420 }}>
                      <Typography sx={{ fontFamily: 'var(--sp-font-mono)', fontSize: 14, fontWeight: 500 }}>{skill.name}</Typography>
                      <Typography sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.45 }}>{skill.description}</Typography>
                      {skill.overrides ? (
                        <Typography sx={{ fontSize: 12, color: 'warning.main' }}>Replaces the built-in skill of the same name</Typography>
                      ) : null}
                    </TableCell>
                    <TableCell>{SOURCE_LABELS[skill.source] || skill.source}</TableCell>
                    <TableCell>
                      {skill.files} ({formatBytes(skill.bytes)})
                    </TableCell>
                    <TableCell>
                      <Switch
                        checked={Boolean(skill.enabled)}
                        disabled={busy}
                        onChange={(e) => handleToggle(skill, e.target.checked)}
                        slotProps={{ input: { role: 'switch', 'aria-label': `Use ${skill.name} for everyone` } }}
                      />
                    </TableCell>
                    <TableCell align="right">
                      {skill.source === 'server' ? (
                        <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end' }}>
                          <Button size="small" variant="outlined" onClick={() => setEditing(skill)} disabled={busy} aria-label={`Edit ${skill.name}`}>
                            Edit
                          </Button>
                          <Button size="small" color="error" onClick={() => setToDelete(skill)} disabled={busy} aria-label={`Delete ${skill.name}`}>
                            Delete
                          </Button>
                        </Box>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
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
