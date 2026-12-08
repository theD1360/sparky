import React, { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { Alert, Box, Button, Typography } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../components/common';
import { announce } from '../components/chat/announce';
import TaskList, { TaskListSkeleton } from '../components/tasks/TaskList';
import TaskEmptyState from '../components/tasks/TaskEmptyState';
import TaskDialog from '../components/tasks/TaskDialog';
import RunHistoryDrawer from '../components/tasks/RunHistoryDrawer';
import { useAuth } from '../components/auth/AuthProvider';
import {
  useScheduledTasks,
  useScheduledTaskRunFeed,
  useToggleScheduledTask,
  useDeleteScheduledTask,
  useRunScheduledTaskNow,
} from '../query/hooks/useScheduledTasks';
import { writeLastSeen } from '../utils/taskRuns';

/**
 * Scheduled tasks: the list, create/edit dialog, run history and delete confirm. Rendered inside the app
 * shell (App.js); `onOpenChat(chatId)` opens a run's chat.
 */
function Tasks({ onOpenChat }) {
  const { user } = useAuth();
  const userId = (user && user.id) || null;
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { tasks, isPending, isError, error, refetch } = useScheduledTasks();
  const feed = useScheduledTaskRunFeed();
  const toggle = useToggleScheduledTask();
  const remove = useDeleteScheduledTask();
  const runNow = useRunScheduledTaskNow();

  const [dialog, setDialog] = useState({ open: false, task: null, prefill: null });
  const [historyTask, setHistoryTask] = useState(null);
  const [deleteTask, setDeleteTask] = useState(null);
  const [actionError, setActionError] = useState('');

  // Looking at the page clears the sidebar dot, now and whenever a newer run lands while it is open.
  useEffect(() => {
    if (userId) writeLastSeen(userId);
  }, [userId, feed.dataUpdatedAt]);
  useEffect(() => {
    if (!userId) return undefined;
    return () => writeLastSeen(userId);
  }, [userId]);

  const openNew = useCallback((prefill = null) => setDialog({ open: true, task: null, prefill }), []);

  // `/tasks?new=1` (the "Schedule a task" suggestion) opens the dialog once, then drops the parameter.
  useEffect(() => {
    if (searchParams.get('new') === '1') {
      openNew();
      const next = new URLSearchParams(searchParams);
      next.delete('new');
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams, openNew]);

  // "Schedule..." on a plan arrives as router state ({ newTask: { name, prompt } }): open the dialog prefilled
  // once, then drop the state so a reload or Back does not open it again.
  const newTask = location.state && location.state.newTask;
  useEffect(() => {
    if (!newTask) return;
    openNew(newTask);
    navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  }, [newTask, openNew, navigate, location.pathname, location.search]);

  const fail = (e, fallback) => setActionError((e && (e.detail || e.message)) || fallback);

  const onToggle = (task, enabled) => {
    setActionError('');
    toggle.mutate(
      { id: task.id, enabled },
      {
        onError: (e) => fail(e, `Could not ${enabled ? 'resume' : 'pause'} ${task.name}.`),
        onSuccess: () => announce(`${task.name} ${enabled ? 'enabled' : 'paused'}`),
      }
    );
  };
  const onRunNow = (task) => {
    setActionError('');
    runNow.mutate(
      { id: task.id },
      {
        onError: (e) => fail(e, `Could not start ${task.name}.`),
        onSuccess: () => announce(`${task.name} started`),
      }
    );
  };
  const confirmDelete = async () => {
    const task = deleteTask;
    try {
      await remove.mutateAsync({ id: task.id });
      announce(`${task.name} deleted`);
    } catch (e) {
      fail(e, `Could not delete ${task.name}.`);
    }
    setDeleteTask(null);
  };

  return (
    <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
      <Box sx={{ width: '100%', maxWidth: 760, mx: 'auto', px: { xs: 2, sm: 3 }, py: { xs: 2, sm: 3 }, boxSizing: 'border-box' }}>
        <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 2, mb: 2 }}>
          <Typography sx={{ fontSize: 14, color: 'text.muted', pt: 1 }}>
            Prompts Sparky runs on a schedule. Each run leaves its result in a chat.
          </Typography>
          {tasks.length > 0 && (
            <Button variant="contained" startIcon={<AddIcon />} onClick={() => openNew()} sx={{ flexShrink: 0 }}>
              New task
            </Button>
          )}
        </Box>

        {actionError && (
          <Alert severity="error" onClose={() => setActionError('')} sx={{ mb: 2 }}>
            {actionError}
          </Alert>
        )}

        {isPending && <TaskListSkeleton />}
        {isError && (
          <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
            {(error && (error.detail || error.message)) || 'Could not load scheduled tasks.'}
          </Alert>
        )}
        {!isPending && !isError && tasks.length === 0 && (
          <TaskEmptyState onCreate={() => openNew()} onPickExample={(example) => openNew(example)} />
        )}
        {tasks.length > 0 && (
          <TaskList
            tasks={tasks}
            onToggle={onToggle}
            onRunNow={onRunNow}
            onEdit={(task) => setDialog({ open: true, task, prefill: null })}
            onHistory={setHistoryTask}
            onDelete={setDeleteTask}
          />
        )}
      </Box>

      <TaskDialog
        open={dialog.open}
        task={dialog.task}
        prefill={dialog.prefill}
        onClose={() => setDialog((d) => ({ ...d, open: false }))}
      />
      <RunHistoryDrawer task={historyTask} onClose={() => setHistoryTask(null)} onOpenChat={onOpenChat} />
      <ConfirmDialog
        open={Boolean(deleteTask)}
        title={deleteTask ? `Delete "${deleteTask.name}"?` : 'Delete task?'}
        message="The task stops running and its run history is removed. Chats from past runs stay. This can't be undone."
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={confirmDelete}
        onClose={() => setDeleteTask(null)}
      />
    </Box>
  );
}

export default Tasks;
