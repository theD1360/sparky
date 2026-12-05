import React, { useCallback, useState } from 'react';
import { Alert, Button, Snackbar } from '@mui/material';
import { useRunNotifications } from '../../query/hooks/useRunNotifications';
import { isFailedRun } from '../../utils/taskRuns';

/** The toast text for a finished run. */
export const runToastMessage = (run) => `${run.task_name || 'Task'} ${isFailedRun(run) ? 'failed' : 'finished'}`;

/**
 * Mounted once in the app shell: shows one toast per finished scheduled run (queued if several finish
 * together), with "Open chat" when the run has a chat. `onOpenChat(chatId)` navigates.
 */
function RunToast({ onOpenChat }) {
  const [queue, setQueue] = useState([]);
  const [closing, setClosing] = useState(false);
  const enqueue = useCallback((run) => setQueue((q) => [...q, run]), []);
  useRunNotifications(enqueue);

  const run = queue[0];
  const close = (event, reason) => {
    if (reason === 'clickaway') return;
    setClosing(true);
  };

  return (
    <Snackbar
      key={run ? run.id : 'none'}
      open={Boolean(run) && !closing}
      autoHideDuration={8000}
      onClose={close}
      slotProps={{
        transition: {
          onExited: () => {
            setQueue((q) => q.slice(1));
            setClosing(false);
          },
        },
      }}
      anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
    >
      {run ? (
        <Alert
          severity={isFailedRun(run) ? 'error' : 'success'}
          variant="outlined"
          sx={{ bgcolor: 'background.paper', alignItems: 'center' }}
          action={
            run.chat_id ? (
              <Button
                size="small"
                color="inherit"
                onClick={() => {
                  setClosing(true);
                  onOpenChat(run.chat_id);
                }}
              >
                Open chat
              </Button>
            ) : undefined
          }
        >
          {runToastMessage(run)}
        </Alert>
      ) : undefined}
    </Snackbar>
  );
}

export default RunToast;
