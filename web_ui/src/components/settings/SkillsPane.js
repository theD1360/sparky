import React, { useMemo, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useAuth } from '../auth/AuthProvider';
import { useSkills, useSetSkillEnabled, useSetSkillUnattended, useDeleteSkill } from '../../query/hooks/useSkills';
import { useChats } from '../../query/hooks/useChats';
import SkillRow from './SkillRow';
import AddSkillDialog from './AddSkillDialog';
import EditSkillDialog from './EditSkillDialog';
import UpdateSkillDialog from './UpdateSkillDialog';

function GroupHeading({ children, action }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pt: 3, pb: 0.5, minHeight: 40 }}>
      <Typography component="h3" sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted' }}>
        {children}
      </Typography>
      {action}
    </Box>
  );
}

const AddButton = (props) => (
  <Button size="small" startIcon={<AddIcon />} {...props}>
    Add skill
  </Button>
);

/**
 * Settings → Skills: built-in, server and your own skills, each with an on/off switch. `onOpenChat(chatId)` opens
 * the chat a Sparky draft came from (the settings dialog closes first, which the caller does).
 */
export default function SkillsPane({ enabled = true, onOpenChat }) {
  const { user } = useAuth();
  const skillsQuery = useSkills({ enabled });
  const chats = useChats();
  const setEnabled = useSetSkillEnabled();
  const setUnattended = useSetSkillUnattended();
  const remove = useDeleteSkill();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(null);
  const [checking, setChecking] = useState(null);
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null); // { ok, text }

  const { skills } = skillsQuery;
  const chatNames = useMemo(() => {
    const names = {};
    [...chats.active, ...chats.archived].forEach((c) => {
      if (c && c.id && c.name) names[c.id] = c.name;
    });
    return names;
  }, [chats.active, chats.archived]);
  const builtIn = skills.filter((s) => s.source === 'built-in');
  const server = skills.filter((s) => s.source === 'server');
  const team = skills.filter((s) => s.source === 'team');
  const mine = skills.filter((s) => s.source === 'user');

  const handleToggle = async (skill, on) => {
    setMessage(null);
    try {
      await setEnabled.mutateAsync({ source: skill.source, name: skill.name, enabled: on });
      announce(`${skill.name} ${on ? 'on' : 'off'}`);
    } catch (e) {
      setMessage({ ok: false, text: e.detail || e.message || 'Could not change the skill' });
    }
  };

  const handleUnattended = async (skill, allow) => {
    setMessage(null);
    try {
      await setUnattended.mutateAsync({ name: skill.name, allow });
      announce(`${skill.name} ${allow ? 'allowed' : 'not allowed'} in scheduled tasks`);
    } catch (e) {
      setMessage({ ok: false, text: e.detail || e.message || 'Could not change the skill' });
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
      setMessage({ ok: false, text: e.detail || e.message || 'Could not delete the skill' });
    }
    setToDelete(null);
  };

  const row = (skill) => (
    <SkillRow
      key={`${skill.source}/${skill.name}`}
      skill={skill}
      all={skills}
      busy={setEnabled.isPending || setUnattended.isPending || remove.isPending}
      chatNames={chatNames}
      onToggle={handleToggle}
      onToggleUnattended={handleUnattended}
      onEdit={setEditing}
      onDelete={setToDelete}
      onCheckUpdate={setChecking}
      onOpenChat={onOpenChat}
    />
  );

  return (
    <Box>
      <Typography sx={{ fontSize: 13, color: 'text.muted', pt: 1 }}>
        Skills are instructions Sparky follows for a kind of task. It reads one when a task matches its description, or when you type its name after a slash, like /deep-dive.
        Skills you add, and skills Sparky drafts for you, start switched off.
      </Typography>

      <Box aria-live="polite">
        {message ? (
          <Alert severity={message.ok ? 'success' : 'error'} onClose={() => setMessage(null)} sx={{ mt: 1 }}>
            {message.text}
          </Alert>
        ) : null}
      </Box>

      {!user?.id ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 3 }}>Sign in to manage skills.</Typography>
      ) : skillsQuery.isError && skillsQuery.data === undefined ? (
        <Alert severity="error" sx={{ mt: 2 }} action={<Button color="inherit" size="small" onClick={() => skillsQuery.refetch()}>Retry</Button>}>
          {skillsQuery.error?.message || 'Failed to load skills'}
        </Alert>
      ) : skillsQuery.isLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress size={32} aria-label="Loading skills" />
        </Box>
      ) : (
        <>
          <GroupHeading>Built-in</GroupHeading>
          {builtIn.length === 0 ? (
            <Typography sx={{ fontSize: 14, color: 'text.muted', py: 1.5 }}>No built-in skills</Typography>
          ) : (
            builtIn.map(row)
          )}

          {server.length > 0 ? (
            <>
              <GroupHeading>Server</GroupHeading>
              {server.map(row)}
            </>
          ) : null}

          {team.length > 0 ? (
            <>
              <GroupHeading>Team</GroupHeading>
              {team.map(row)}
            </>
          ) : null}

          <GroupHeading action={mine.length > 0 ? <AddButton onClick={() => setAdding(true)} /> : null}>Yours</GroupHeading>
          {mine.length === 0 ? (
            <Box sx={{ py: 1.5 }}>
              <Typography sx={{ fontSize: 14, color: 'text.muted', pb: 1 }}>You have not added any skills.</Typography>
              <AddButton variant="outlined" onClick={() => setAdding(true)} />
            </Box>
          ) : (
            mine.map(row)
          )}
        </>
      )}

      {adding ? <AddSkillDialog open onClose={() => setAdding(false)} /> : null}
      <EditSkillDialog skill={editing} onClose={() => setEditing(null)} />
      {checking ? <UpdateSkillDialog skill={checking} onClose={() => setChecking(null)} /> : null}

      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : 'Delete skill?'}
        message="The skill and its files are removed. Sparky stops using it from your next message."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onClose={() => setToDelete(null)}
        onConfirm={handleDelete}
      />
    </Box>
  );
}
