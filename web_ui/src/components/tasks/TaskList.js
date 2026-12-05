import React from 'react';
import { Box, Skeleton } from '@mui/material';
import TaskRow from './TaskRow';

/** Placeholder rows while the first load is running. */
export function TaskListSkeleton() {
  return (
    <Box component="ul" aria-busy="true" aria-label="Loading tasks" sx={{ m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      {[0, 1, 2].map((i) => (
        <Box key={i} component="li" sx={{ listStyle: 'none', p: 2, border: 1, borderColor: 'border.default', borderRadius: '14px' }}>
          <Skeleton variant="text" width="40%" height={24} />
          <Skeleton variant="text" width="60%" />
          <Skeleton variant="text" width="30%" />
        </Box>
      ))}
    </Box>
  );
}

/** The tasks as a list of rows. */
function TaskList({ tasks, ...actions }) {
  return (
    <Box component="ul" aria-label="Scheduled tasks" sx={{ m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      {tasks.map((task) => (
        <TaskRow key={task.id} task={task} {...actions} />
      ))}
    </Box>
  );
}

export default TaskList;
