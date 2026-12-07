import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Avatar,
  Box,
  ButtonBase,
  Collapse,
  Divider,
  IconButton,
  ListItemIcon,
  ListItemText,
  Menu,
  MenuItem,
  TextField,
} from '@mui/material';
import {
  Add as AddIcon,
  Check as CheckIcon,
  ChevronRight as ChevronRightIcon,
  Close as CloseIcon,
  ExpandMore as ExpandMoreIcon,
  EventRepeatOutlined as TasksIcon,
  HubOutlined as BrainIcon,
  DescriptionOutlined as DocumentsIcon,
  HelpOutline as HelpIcon,
  ManageAccountsOutlined as AccountIcon,
  MoreHoriz as MoreIcon,
  AdminPanelSettingsOutlined as AdminIcon,
  SettingsOutlined as SettingsIcon,
  ViewSidebarOutlined as SidebarIcon,
} from '@mui/icons-material';
import { SparkMark } from '../common';
import { UNREAD_LABEL, badgeText, isChatUnread, unreadCountOf } from '../../utils/chatUnread';

const DAY_MS = 24 * 60 * 60 * 1000;
const GROUP_ORDER = ['Today', 'Yesterday', 'Earlier this week', 'Older'];

const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** Bucket chats by recency of their updated timestamp. Empty groups are omitted. */
export function groupChatsByRecency(chats, now = new Date()) {
  const today = startOfDay(now);
  const buckets = { Today: [], Yesterday: [], 'Earlier this week': [], Older: [] };
  const stamp = (c) => {
    const t = c.updated_at ? new Date(c.updated_at).getTime() : NaN;
    return Number.isNaN(t) ? 0 : t;
  };
  [...chats]
    .sort((a, b) => stamp(b) - stamp(a))
    .forEach((chat) => {
      const t = stamp(chat);
      const days = t ? Math.round((today - startOfDay(new Date(t))) / DAY_MS) : Infinity;
      if (days <= 0) buckets.Today.push(chat);
      else if (days === 1) buckets.Yesterday.push(chat);
      else if (days < 7) buckets['Earlier this week'].push(chat);
      else buckets.Older.push(chat);
    });
  return GROUP_ORDER.filter((g) => buckets[g].length > 0).map((g) => ({ label: g, chats: buckets[g] }));
}

const visuallyHidden = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
};

function ChatRow({
  chat,
  selected,
  disabled,
  muted,
  unreadCount = 0,
  renaming,
  renameValue,
  renameFocusToken,
  onRenameChange,
  onRenameSave,
  onRenameCancel,
  getChatTitle,
  onSelect,
  onOpenMenu,
}) {
  const title = getChatTitle ? getChatTitle(chat) : chat.chat_name;
  const unread = unreadCount > 0;
  const badge = badgeText(unreadCount);
  const nameInputRef = useRef(null);
  // The actions menu returns focus to its trigger while it closes; the parent bumps renameFocusToken
  // after that, and the field then takes focus with its text selected.
  useEffect(() => {
    if (renaming && renameFocusToken && nameInputRef.current) {
      nameInputRef.current.focus();
      nameInputRef.current.select();
    }
  }, [renaming, renameFocusToken]);
  if (renaming) {
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.25, minHeight: 44 }}>
        <TextField
          value={renameValue}
          onChange={(e) => onRenameChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onRenameSave();
            else if (e.key === 'Escape') {
              e.stopPropagation(); // do not also close the mobile drawer
              onRenameCancel();
            }
          }}
          size="small"
          fullWidth
          inputRef={nameInputRef}
          inputProps={{ 'aria-label': 'Chat name' }}
        />
        <IconButton size="small" aria-label="Save name" onClick={onRenameSave}>
          <CheckIcon fontSize="small" />
        </IconButton>
        <IconButton size="small" aria-label="Cancel rename" onClick={onRenameCancel}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>
    );
  }

  return (
    <Box
      sx={{
        position: 'relative',
        display: 'flex',
        alignItems: 'center',
        borderRadius: '10px',
        bgcolor: selected ? 'surface.hover' : 'transparent',
        '&:hover': { bgcolor: 'surface.hover' },
        '& .row-more': { opacity: 0 },
        '&:hover .row-more, &:focus-within .row-more, & .row-more.Mui-focusVisible': { opacity: 1 },
        '@media (hover: none)': { '& .row-more': { opacity: 1 } },
      }}
    >
      <ButtonBase
        onClick={() => onSelect(chat.chat_id)}
        disabled={disabled}
        aria-current={selected ? 'page' : undefined}
        title={title}
        sx={{
          flex: 1,
          minWidth: 0,
          height: 40,
          px: 1.25,
          pr: 5.5,
          justifyContent: 'flex-start',
          borderRadius: '10px',
          fontSize: 14,
          textAlign: 'left',
          color: muted ? 'text.muted' : selected ? 'text.primary' : 'text.secondary',
          // Inside a scroll container: keep the focus ring inside the row so it is not clipped.
          '&.Mui-focusVisible': { outlineOffset: '-2px' },
        }}
      >
        <Box
          component="span"
          sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: unread ? 600 : 'inherit', color: unread && !muted ? 'text.primary' : 'inherit' }}
        >
          {title}
        </Box>
        {unread && (
          <>
            <Box
              component="span"
              aria-hidden="true"
              data-testid="unread-dot"
              sx={{ ml: 1, flexShrink: 0, width: 8, height: 8, borderRadius: '50%', bgcolor: 'primary.main' }}
            />
            {badge && (
              <Box component="span" aria-hidden="true" data-testid="unread-badge" sx={{ ml: 0.75, flexShrink: 0, fontSize: 12, color: 'text.muted' }}>
                {badge}
              </Box>
            )}
            <Box component="span" sx={visuallyHidden}>{UNREAD_LABEL}</Box>
          </>
        )}
      </ButtonBase>
      <IconButton
        className="row-more"
        size="small"
        aria-label={`More actions for ${title}`}
        aria-haspopup="menu"
        disabled={disabled || Boolean(chat.optimistic)}
        onClick={(e) => onOpenMenu(e.currentTarget, chat.chat_id)}
        sx={{ position: 'absolute', right: 2, top: 2, '&.Mui-focusVisible': { outlineOffset: '-2px' } }}
      >
        <MoreIcon fontSize="small" />
      </IconButton>
    </Box>
  );
}

/** Chats made by scheduled task runs (kept out of the recency groups so they do not flood the list). */
export const isScheduledChat = (chat) => Boolean(chat && chat.scheduled_task);

const groupLabelSx = { px: 1.25, pt: 2.25, pb: 0.75, fontSize: 12, color: 'text.muted' };

const initialsOf = (user) => {
  const name = (user && (user.username || user.email)) || '';
  return name ? name.substring(0, 2).toUpperCase() : 'U';
};

/**
 * Left navigation: brand row, "New chat", chats grouped by recency, archived group and the account row.
 */
function Sidebar({
  chats,
  archivedChats,
  currentChatId,
  hiddenChatId,
  getChatTitle,
  busy,
  renamingChatId,
  renameValue,
  renameFocusToken,
  onRenameChange,
  onRenameSave,
  onRenameCancel,
  showArchived,
  onToggleArchived,
  onSelectChat,
  onNewChat,
  onOpenTasks,
  tasksActive = false,
  tasksIndicator = 'none',
  onOpenBrain,
  brainActive = false,
  onOpenDocuments,
  documentsActive = false,
  unseenRunIds = null,
  onGoHome,
  onCollapse,
  onOpenChatMenu,
  user,
  isAdmin,
  onOpenSettings,
  onOpenAccount,
  onOpenHelp,
  onOpenAdmin,
}) {
  const [accountAnchor, setAccountAnchor] = useState(null);
  const [scheduledOpen, setScheduledOpen] = useState(false);
  const visible = useMemo(() => chats.filter((c) => c.chat_id !== hiddenChatId), [chats, hiddenChatId]);
  const regular = useMemo(() => visible.filter((c) => !isScheduledChat(c)), [visible]);
  const scheduled = useMemo(
    () => groupChatsByRecency(visible.filter(isScheduledChat)).flatMap((g) => g.chats),
    [visible]
  );
  const groups = useMemo(() => groupChatsByRecency(regular), [regular]);
  // The open chat's row is never hidden inside a collapsed section.
  const scheduledUnseen = scheduled.some(
    (c) => unseenRunIds && c.scheduled_task && unseenRunIds.has(c.scheduled_task.run_id)
  );
  const scheduledHasUnread = scheduled.some((c) => isChatUnread(c, currentChatId));
  const scheduledShown = scheduledOpen || scheduled.some((c) => c.chat_id === currentChatId);

  const closeAccount = () => setAccountAnchor(null);
  const choose = (fn) => () => {
    closeAccount();
    fn();
  };

  const renderRow = (chat, muted) => (
    <ChatRow
      key={chat.chat_id}
      chat={chat}
      muted={muted}
      unreadCount={isChatUnread(chat, currentChatId) ? unreadCountOf(chat) : 0}
      selected={currentChatId === chat.chat_id}
      disabled={busy}
      getChatTitle={getChatTitle}
      renaming={renamingChatId === chat.chat_id}
      renameValue={renameValue}
      renameFocusToken={renameFocusToken}
      onRenameChange={onRenameChange}
      onRenameSave={() => onRenameSave(chat.chat_id)}
      onRenameCancel={onRenameCancel}
      onSelect={onSelectChat}
      onOpenMenu={onOpenChatMenu}
    />
  );

  return (
    <Box
      component="nav"
      aria-label="Chats"
      sx={{
        width: '100%',
        height: '100%',
        boxSizing: 'border-box',
        display: 'flex',
        flexDirection: 'column',
        bgcolor: 'surface.sidebar',
        p: 1.5,
        gap: 0.5,
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pl: 0.5, pb: 1 }}>
        <ButtonBase
          onClick={onGoHome}
          aria-label="Sparky, go to new chat"
          sx={{ gap: 1.25, minHeight: 44, px: 1, borderRadius: '10px', fontSize: 16, fontWeight: 600, letterSpacing: '-0.01em', color: 'text.primary' }}
        >
          <SparkMark size={22} />
          Sparky
        </ButtonBase>
        {onCollapse && (
          <IconButton aria-label="Collapse sidebar" onClick={onCollapse}>
            <SidebarIcon />
          </IconButton>
        )}
      </Box>

      <ButtonBase
        onClick={onNewChat}
        sx={{ height: 44, px: 1.25, gap: 1.25, justifyContent: 'flex-start', borderRadius: '10px', fontSize: 14, color: 'text.primary', '&:hover': { bgcolor: 'surface.hover' } }}
      >
        <AddIcon sx={{ fontSize: 18 }} />
        New chat
      </ButtonBase>

      {onOpenTasks && (
        <ButtonBase
          onClick={onOpenTasks}
          aria-current={tasksActive ? 'page' : undefined}
          sx={{ height: 44, px: 1.25, gap: 1.25, justifyContent: 'flex-start', borderRadius: '10px', fontSize: 14, color: 'text.primary', bgcolor: tasksActive ? 'surface.hover' : 'transparent', '&:hover': { bgcolor: 'surface.hover' } }}
        >
          <TasksIcon sx={{ fontSize: 18 }} />
          Tasks
          {tasksIndicator !== 'none' && (
            <>
              <Box
                component="span"
                aria-hidden="true"
                data-testid="tasks-dot"
                sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: tasksIndicator === 'failed' ? 'error.main' : 'success.main' }}
              />
              <Box component="span" sx={visuallyHidden}>
                {tasksIndicator === 'failed' ? 'A task run failed' : 'New task runs'}
              </Box>
            </>
          )}
        </ButtonBase>
      )}

      {onOpenBrain && (
        <ButtonBase
          onClick={onOpenBrain}
          aria-current={brainActive ? 'page' : undefined}
          sx={{ height: 44, px: 1.25, gap: 1.25, justifyContent: 'flex-start', borderRadius: '10px', fontSize: 14, color: 'text.primary', bgcolor: brainActive ? 'surface.hover' : 'transparent', '&:hover': { bgcolor: 'surface.hover' } }}
        >
          <BrainIcon sx={{ fontSize: 18 }} />
          Brain
        </ButtonBase>
      )}

      {onOpenDocuments && (
        <ButtonBase
          onClick={onOpenDocuments}
          aria-current={documentsActive ? 'page' : undefined}
          sx={{ height: 44, px: 1.25, gap: 1.25, justifyContent: 'flex-start', borderRadius: '10px', fontSize: 14, color: 'text.primary', bgcolor: documentsActive ? 'surface.hover' : 'transparent', '&:hover': { bgcolor: 'surface.hover' } }}
        >
          <DocumentsIcon sx={{ fontSize: 18 }} />
          Documents
        </ButtonBase>
      )}

      <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column' }}>
        {groups.map((group) => (
          <Box key={group.label} component="section" aria-label={group.label}>
            <Box sx={groupLabelSx}>{group.label}</Box>
            {group.chats.map((chat) => renderRow(chat, false))}
          </Box>
        ))}
        {groups.length === 0 && scheduled.length === 0 && <Box sx={{ ...groupLabelSx, pt: 2 }}>No chats yet</Box>}

        {scheduled.length > 0 && (
          <Box sx={{ mt: 2 }}>
            <ButtonBase
              onClick={() => setScheduledOpen((v) => !v)}
              aria-expanded={scheduledShown}
              sx={{ width: '100%', minHeight: 36, px: 1.25, justifyContent: 'space-between', borderRadius: '10px', fontSize: 12, color: 'text.muted', '&:hover': { bgcolor: 'surface.hover' }, '&.Mui-focusVisible': { outlineOffset: '-2px' } }}
            >
              <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
                {`Scheduled (${scheduled.length})`}
                {scheduledHasUnread && !scheduledUnseen && (
                  <>
                    <Box
                      component="span"
                      aria-hidden="true"
                      data-testid="scheduled-unread-dot"
                      sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'primary.main' }}
                    />
                    <Box component="span" sx={visuallyHidden}>{UNREAD_LABEL}</Box>
                  </>
                )}
                {scheduledUnseen && (
                  <>
                    <Box
                      component="span"
                      aria-hidden="true"
                      data-testid="scheduled-dot"
                      sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'success.main' }}
                    />
                    <Box component="span" sx={visuallyHidden}>New scheduled runs</Box>
                  </>
                )}
              </Box>
              {scheduledShown ? <ExpandMoreIcon sx={{ fontSize: 18 }} /> : <ChevronRightIcon sx={{ fontSize: 18 }} />}
            </ButtonBase>
            <Collapse in={scheduledShown} unmountOnExit>
              {scheduled.map((chat) => renderRow(chat, false))}
            </Collapse>
          </Box>
        )}

        <Box sx={{ mt: 2 }}>
          <ButtonBase
            onClick={onToggleArchived}
            aria-expanded={showArchived}
            sx={{ width: '100%', minHeight: 36, px: 1.25, justifyContent: 'space-between', borderRadius: '10px', fontSize: 12, color: 'text.muted', '&:hover': { bgcolor: 'surface.hover' }, '&.Mui-focusVisible': { outlineOffset: '-2px' } }}
          >
            Archived
            {showArchived ? <ExpandMoreIcon sx={{ fontSize: 18 }} /> : <ChevronRightIcon sx={{ fontSize: 18 }} />}
          </ButtonBase>
          <Collapse in={showArchived} unmountOnExit>
            {archivedChats.map((chat) => renderRow(chat, true))}
            {archivedChats.length === 0 && <Box sx={{ ...groupLabelSx, pt: 1 }}>No archived chats</Box>}
          </Collapse>
        </Box>
      </Box>

      <ButtonBase
        onClick={(e) => setAccountAnchor(e.currentTarget)}
        aria-haspopup="menu"
        aria-label={`Account menu for ${(user && (user.username || user.email)) || 'user'}`}
        sx={{ height: 52, px: 1, gap: 1.25, justifyContent: 'flex-start', borderRadius: '10px', textAlign: 'left', '&:hover': { bgcolor: 'surface.hover' } }}
      >
        <Avatar sx={{ width: 30, height: 30, fontSize: 12, fontWeight: 600, bgcolor: 'surface.selected', color: 'text.primary' }}>
          {initialsOf(user)}
        </Avatar>
        <Box component="span" sx={{ display: 'flex', flexDirection: 'column', lineHeight: 1.25, minWidth: 0 }}>
          <Box component="span" sx={{ fontSize: 14, color: 'text.primary', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {user ? user.username || user.email : 'Not signed in'}
          </Box>
          <Box component="span" sx={{ fontSize: 12, color: 'text.muted' }}>Settings</Box>
        </Box>
      </ButtonBase>
      <Menu
        anchorEl={accountAnchor}
        open={Boolean(accountAnchor)}
        onClose={closeAccount}
        anchorOrigin={{ vertical: 'top', horizontal: 'left' }}
        transformOrigin={{ vertical: 'bottom', horizontal: 'left' }}
      >
        <MenuItem onClick={choose(onOpenSettings)}>
          <ListItemIcon><SettingsIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Settings</ListItemText>
        </MenuItem>
        <MenuItem onClick={choose(onOpenAccount)}>
          <ListItemIcon><AccountIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Account</ListItemText>
        </MenuItem>
        <MenuItem onClick={choose(onOpenHelp)}>
          <ListItemIcon><HelpIcon fontSize="small" /></ListItemIcon>
          <ListItemText>Help</ListItemText>
        </MenuItem>
        {isAdmin && <Divider key="admin-divider" />}
        {isAdmin && (
          <MenuItem key="admin" onClick={choose(onOpenAdmin)}>
            <ListItemIcon><AdminIcon fontSize="small" /></ListItemIcon>
            <ListItemText>Admin</ListItemText>
          </MenuItem>
        )}
      </Menu>
    </Box>
  );
}

export default Sidebar;
