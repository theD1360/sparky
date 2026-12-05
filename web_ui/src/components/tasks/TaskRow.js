import React, { useState } from 'react';
import { Box, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, Switch, Tooltip, Typography } from '@mui/material';
import {
  DeleteOutline as DeleteIcon,
  EditOutlined as EditIcon,
  HistoryOutlined as HistoryIcon,
  MoreHoriz as MoreIcon,
  PlayArrowOutlined as RunIcon,
} from '@mui/icons-material';
import StatusChip from './StatusChip';
import { formatDateTime } from './format';
import { relativeTime } from '../../utils/relativeTime';

/** "in 3 hours" with the exact time in a tooltip, or why there is no next run. */
function NextRun({ task }) {
  if (!task.enabled) return <span>Paused</span>;
  if (!task.next_run_at) return <span>No upcoming run</span>;
  const absolute = formatDateTime(task.next_run_at, task.schedule && task.schedule.timezone);
  return (
    <Tooltip title={absolute} describeChild>
      <Box component="time" dateTime={task.next_run_at} tabIndex={0} sx={{ borderRadius: '4px' }}>
        Next {relativeTime(task.next_run_at)}
      </Box>
    </Tooltip>
  );
}

/** One task: name, schedule, next run, last status, enabled switch and the actions menu. */
function TaskRow({ task, onToggle, onRunNow, onEdit, onHistory, onDelete }) {
  const [anchor, setAnchor] = useState(null);
  const close = () => setAnchor(null);
  const choose = (fn) => () => {
    close();
    fn(task);
  };
  const menuId = `task-menu-${task.id}`;

  return (
    <Box
      component="li"
      sx={{
        listStyle: 'none',
        display: 'flex',
        alignItems: 'center',
        gap: 1,
        p: { xs: 1.5, sm: 2 },
        border: 1,
        borderColor: 'border.default',
        borderRadius: '14px',
        bgcolor: 'background.paper',
      }}
    >
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Typography
            component="h2"
            sx={{ fontSize: 15, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '100%' }}
          >
            {task.name}
          </Typography>
          <StatusChip status={task.last_status} />
        </Box>
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{task.human_schedule}</Typography>
        <Typography component="div" sx={{ fontSize: 13, color: 'text.muted' }}>
          <NextRun task={task} />
        </Typography>
      </Box>
      <Switch
        checked={Boolean(task.enabled)}
        onChange={(e) => onToggle(task, e.target.checked)}
        slotProps={{ input: { 'aria-label': `${task.enabled ? 'Pause' : 'Enable'} ${task.name}` } }}
      />
      <IconButton
        aria-label={`More actions for ${task.name}`}
        aria-haspopup="menu"
        aria-controls={anchor ? menuId : undefined}
        aria-expanded={Boolean(anchor)}
        onClick={(e) => setAnchor(e.currentTarget)}
      >
        <MoreIcon />
      </IconButton>
      <Menu id={menuId} anchorEl={anchor} open={Boolean(anchor)} onClose={close}>
        <MenuItem onClick={choose(onRunNow)}>
          <ListItemIcon><RunIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Run now</ListItemText>
        </MenuItem>
        <MenuItem onClick={choose(onEdit)}>
          <ListItemIcon><EditIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Edit</ListItemText>
        </MenuItem>
        <MenuItem onClick={choose(onHistory)}>
          <ListItemIcon><HistoryIcon fontSize="small" /></ListItemIcon>
          <ListItemText>History</ListItemText>
        </MenuItem>
        <MenuItem onClick={choose(onDelete)} sx={{ color: 'error.main' }}>
          <ListItemIcon><DeleteIcon fontSize="small" color="error" /></ListItemIcon>
          <ListItemText>Delete</ListItemText>
        </MenuItem>
      </Menu>
    </Box>
  );
}

export default TaskRow;
