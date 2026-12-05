import React from 'react';
import { Divider, ListItemIcon, ListItemText, Menu, MenuItem } from '@mui/material';
import {
  DeleteOutline as DeleteIcon,
  EditOutlined as EditIcon,
  ArchiveOutlined as ArchiveIcon,
  UnarchiveOutlined as UnarchiveIcon,
} from '@mui/icons-material';

/** Rename / archive / delete menu for a chat (unarchive / delete for archived chats). */
function ChatActionsMenu({ anchorEl, archived, onClose, onExited, onRename, onArchive, onUnarchive, onDelete }) {
  const items = archived
    ? [
        <MenuItem key="unarchive" onClick={onUnarchive}>
          <ListItemIcon><UnarchiveIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Unarchive</ListItemText>
        </MenuItem>,
      ]
    : [
        <MenuItem key="rename" onClick={onRename}>
          <ListItemIcon><EditIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Rename</ListItemText>
        </MenuItem>,
        <MenuItem key="archive" onClick={onArchive}>
          <ListItemIcon><ArchiveIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Archive</ListItemText>
        </MenuItem>,
      ];

  return (
    <Menu anchorEl={anchorEl} open={Boolean(anchorEl)} onClose={onClose} slotProps={{ transition: { onExited } }}>
      {items}
      <Divider key="divider" />
      <MenuItem key="delete" onClick={onDelete} sx={{ color: 'error.main' }}>
        <ListItemIcon sx={{ color: 'inherit' }}><DeleteIcon fontSize="small" /></ListItemIcon>
        <ListItemText>Delete</ListItemText>
      </MenuItem>
    </Menu>
  );
}

export default ChatActionsMenu;
