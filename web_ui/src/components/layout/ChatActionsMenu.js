import React from 'react';
import { Divider, ListItemIcon, ListItemText, Menu, MenuItem } from '@mui/material';
import {
  DeleteOutline as DeleteIcon,
  EditOutlined as EditIcon,
  ArchiveOutlined as ArchiveIcon,
  UnarchiveOutlined as UnarchiveIcon,
  Check as CheckIcon,
  PsychologyAltOutlined as LearningIcon,
  MarkChatUnreadOutlined as UnreadIcon,
  RecordVoiceOverOutlined as SpeakerIcon,
} from '@mui/icons-material';

/** Rename / archive / don't-learn toggle / delete menu for a chat (unarchive / delete for archived chats). */
function ChatActionsMenu({ anchorEl, archived, learningEnabled = true, onToggleLearning, onSetSpeaker, onMarkUnread, onClose, onExited, onRename, onArchive, onUnarchive, onDelete }) {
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
      {onMarkUnread && !archived && (
        <MenuItem key="unread" onClick={onMarkUnread}>
          <ListItemIcon><UnreadIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Mark as unread</ListItemText>
        </MenuItem>
      )}
      {onToggleLearning && (
        <MenuItem key="learning" role="menuitemcheckbox" aria-checked={!learningEnabled} onClick={onToggleLearning}>
          <ListItemIcon><LearningIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Don&apos;t learn from this chat</ListItemText>
          {!learningEnabled && <CheckIcon fontSize="small" sx={{ ml: 1.5 }} />}
        </MenuItem>
      )}
      {onSetSpeaker && !archived && (
        <MenuItem key="speaker" onClick={onSetSpeaker}>
          <ListItemIcon><SpeakerIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Someone else is talking…</ListItemText>
        </MenuItem>
      )}
      <Divider key="divider" />
      <MenuItem key="delete" onClick={onDelete} sx={{ color: 'error.main' }}>
        <ListItemIcon sx={{ color: 'inherit' }}><DeleteIcon fontSize="small" /></ListItemIcon>
        <ListItemText>Delete</ListItemText>
      </MenuItem>
    </Menu>
  );
}

export default ChatActionsMenu;
