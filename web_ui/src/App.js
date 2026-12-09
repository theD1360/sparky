import React, { useMemo, useState, useEffect, useRef, useCallback, startTransition } from 'react';
import { useNavigate, useParams, useLocation } from 'react-router-dom';
import ReconnectingWebSocket from 'reconnecting-websocket';
import { apiUrl, getChatWsUrl } from './config';
import { Box, CircularProgress, Drawer, useMediaQuery, useTheme } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { Composer, ChatHeader, MessageList, EmptyHeading, Suggestions, SpeakerDialog } from './components/chat';
import ChatRail from './components/chat/ChatRail';
import { deriveRail } from './utils/chatRail';
import { nestSubAgents } from './components/chat/nestSubAgents';
import { useRailOpen } from './utils/chatRailState';
import { hasAnyPermission } from './utils/permissions';
import { buildMessagesFromHistory, cancelledStatusText, isDuplicateReply, isIdleStatus, isRunningStatus, pairToolResult, thoughtEntry, toolResultEntry, toolUseEntry, userMessageFromFrame } from './components/chat/chatHistory';
import { applyApprovalResolved, approvalEntryFromFrame, resumesTurn, upsertApproval, withPendingApprovals } from './components/chat/approval';
import SpeechOutput from './components/chat/SpeechOutput';
import { Sidebar, ChatActionsMenu } from './components/layout';
import { HelpModal, UserModal, SettingsModal } from './components/modals';
import { SplashScreen, ConfirmDialog } from './components/common';
import Home from './pages/Home';
import Tasks from './pages/Tasks';
import Documents from './pages/Documents';
import DocumentViewer from './pages/DocumentViewer';
import { ToastStack } from './components/common/ToastStack';
import RunToast from './components/tasks/RunToast';
import ChatUnreadManager, { holdUnread, suppressToastFor } from './components/chat/ChatUnreadManager';
import { unreadChatCount } from './utils/chatUnread';
import { useTasksIndicator, useUnseenRunIds } from './query/hooks/useTasksIndicator';
import { useSettings } from './hooks';
import { useAuth } from './components/auth/AuthProvider';
import { stripMarkdown } from './utils/textUtils';
import { deleteChat, uploadChatAttachment } from './services/api';
import { attachmentProblem } from './utils/attachments';
import { useQueryClient } from '@tanstack/react-query';
import { qk } from './query/keys';
import { applyResourceEvent } from './query/resourceEvents';
import { addOptimisticRow, chatSpeaker, isLearningEnabled, removeOptimisticRow, setModelInList } from './query/chatCache';
import { useChats } from './query/hooks/useChats';
import { useChatPlan } from './query/hooks/usePlans';
import { PlanRunContext } from './components/chat/PlanRunContext';
import { useModels } from './query/hooks/useModels';
import { useSkills } from './query/hooks/useSkills';
import { buildSlashItems } from './utils/skills';
import {
  useRenameChat,
  useArchiveChat,
  useUnarchiveChat,
  useDeleteChat,
  useSetChatModel,
  useSetChatLearning,
  useSetChatSpeaker,
  useMarkChatUnread,
} from './query/hooks/useChatMutations';
import { DEFAULT_CHAT_NAME, provisionalTitle } from './components/chat/chatTitle';
import { createChatReadiness } from './utils/chatReadiness';
import { readDraft, writeDraft, clearDraft, isStale, DRAFT_HEARTBEAT_MS } from './utils/draftStorage';
import { readPreferredModel, writePreferredModel } from './utils/preferredModel';

// three.js lives in this lazy chunk, so the chat bundle does not pay for it.
const Brain = React.lazy(() => import('./pages/Brain'));

const SIDEBAR_WIDTH = 268;
const RAIL_WIDTH = 300;
const RAIL_WIDE_QUERY = '(min-width:1200px)'; // the rail starts open from this width
const MAX_TOKENS = 1000000; // 1M token context window
// Fallback refetch of the chat list after a new chat's first reply (normally resource events do it).
const CHAT_LIST_FALLBACK_MS = 6000;
const START_TIMEOUT_MS = 30000; // give up on a start_chat that is never acknowledged
// start_chat is idempotent on the server (an existing bot is reused and chat_ready is sent again), so an
// unacknowledged one is re-sent a few times before the timeout in case the first reply went astray.
const START_RESEND_DELAYS_MS = [4000, 6000, 8000];
const START_TIMEOUT_MESSAGE = "Couldn't start the chat. Check your connection and try again.";
const START_ERROR_FALLBACK = "Couldn't start the chat. Please try again.";
const EMPTY_USAGE = { input_tokens: 0, output_tokens: 0, total_tokens: 0 };

/** Client-side chat id (UUID v4 shape), generated when the first message is sent. */
const generateChatId = () =>
  'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });

function App({ onAppearanceChange }) {
  // Router hooks
  const navigate = useNavigate();
  const location = useLocation();
  const { chatId: urlChatId } = useParams();

  // Settings hook
  const { settings, showNotification, playSound } = useSettings();

  // Auth hook
  const { user, token, logout, getAuthHeaders, refreshAccessToken } = useAuth();

  // Stored server resources live in TanStack Query (see docs/SERVER_STATE.md); the live turn stays local.
  const queryClient = useQueryClient();
  const { models: availableModels, defaultModel, data: modelsData } = useModels();
  const renameChatMutation = useRenameChat();
  const archiveChatMutation = useArchiveChat();
  const unarchiveChatMutation = useUnarchiveChat();
  const deleteChatMutation = useDeleteChat();
  const setChatModelMutation = useSetChatModel();
  const setChatLearningMutation = useSetChatLearning();
  const setChatSpeakerMutation = useSetChatSpeaker();
  const [speakerDialogChatId, setSpeakerDialogChatId] = useState(null);
  const markChatUnreadMutation = useMarkChatUnread();

  // Responsive design
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md')); // md = 900px
  const isSmallMobile = useMediaQuery(theme.breakpoints.down('sm')); // sm = 600px
  const [mobileLeftDrawerOpen, setMobileLeftDrawerOpen] = useState(false);
  const [leftSidebarOpen, setLeftSidebarOpen] = useState(true); // Desktop sidebar state
  // Chat rail (progress, sub-agents, files): remembered open/closed on desktop, a drawer on mobile.
  const isWideScreen = useMediaQuery(RAIL_WIDE_QUERY);
  const [desktopRailOpen, toggleDesktopRail] = useRailOpen(isWideScreen);
  const [mobileRailOpen, setMobileRailOpen] = useState(false);
  const [revealRequest, setRevealRequest] = useState(null); // { id, nonce }: scroll the chat to this entry

  // Chat state
  const [chatMessages, setChatMessages] = useState([]);
  const [isLoadingChat, setIsLoadingChat] = useState(false);
  const [isTyping, setIsTyping] = useState(false);
  const [currentChatId, setCurrentChatId] = useState(null); // null = new-chat state, nothing exists on the server
  const [localChatName, setLocalChatName] = useState('');
  // Id of a chat created by attaching a file before any message was sent (hidden from the sidebar).
  const [draftChatId, setDraftChatId] = useState(null);
  // Provisional display titles of chats created in this session: { [chatId]: { title, at } }.
  // Drives the optimistic sidebar row and the title shown while the server name is still "New Chat".
  const [localChats, setLocalChats] = useState({});
  // Inline error above the composer (refused or timed-out chat start, not-connected send).
  const [composerNotice, setComposerNotice] = useState(null);

  // Tool loading state
  const [toolsLoading, setToolsLoading] = useState([]);
  const [toolsReady, setToolsReady] = useState(false);
  const [totalTools, setTotalTools] = useState(0);

  // Chat readiness - prevents message loss
  const [chatReady, setChatReady] = useState(false);
  const [startPending, setStartPending] = useState(false); // start_chat not yet acknowledged by chat_ready

  // Input state
  const [inputValue, setInputValue] = useState('');
  const [cursorPosition, setCursorPosition] = useState(0);
  const [researchMode, setResearchMode] = useState(false);

  // Speech state
  const [lastBotMessage, setLastBotMessage] = useState('');
  const [isAssistantSpeaking, setIsAssistantSpeaking] = useState(false);

  // Data from server
  const [resources, setResources] = useState([]);
  const [prompts, setPrompts] = useState([]);
  const [toolUses, setToolUses] = useState([]);
  const [toolResults, setToolResults] = useState([]);
  const [showArchivedChats, setShowArchivedChats] = useState(false);
  const { active: userChats, archived: archivedChats } = useChats({ archivedOpen: showArchivedChats });
  // Enabled skills join the MCP prompts in the slash menu (a skill wins over a prompt of the same name).
  const { skills: userSkills } = useSkills();
  const [currentModel, setCurrentModel] = useState('');
  const [draftModel, setDraftModel] = useState(null); // model picked before the chat exists
  const [modelUpdating, setModelUpdating] = useState(false);
  const [renamingChatId, setRenamingChatId] = useState(null);
  const [renameValue, setRenameValue] = useState('');
  const [renameFocusToken, setRenameFocusToken] = useState(0); // bumped once the actions menu has closed after "Rename"
  const renameFocusPendingRef = useRef(false);
  const [suggestionFocusToken, setSuggestionFocusToken] = useState(0); // bumped when a suggestion was picked
  const [chatMenu, setChatMenu] = useState({ anchor: null, chatId: null });
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleting, setDeleting] = useState(false);

  // UI state - Modals
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [showUserModal, setShowUserModal] = useState(false);
  const [showSettingsModal, setShowSettingsModal] = useState(false);
  const [attachedFiles, setAttachedFiles] = useState([]);
  const [isDragging, setIsDragging] = useState(false);

  // Token usage state
  const [tokenUsage, setTokenUsage] = useState(EMPTY_USAGE);
  const [estimatedTokens, setEstimatedTokens] = useState(0); // Cumulative estimated tokens

  // Autocomplete state
  const [autocompleteType, setAutocompleteType] = useState(null);
  const [autocompleteItems, setAutocompleteItems] = useState([]);
  const [autocompleteSelectedIndex, setAutocompleteSelectedIndex] = useState(0);

  // Connection state
  const [connectionStatus, setConnectionStatus] = useState('Connecting...');
  const [reconnectionAttempts, setReconnectionAttempts] = useState(0);
  const [reconnectionError, setReconnectionError] = useState(null);

  // Refs (read by WebSocket handlers, which would otherwise close over stale state)
  const socket = useRef(null);
  const toolsReadyRef = useRef(false);
  const currentChatIdRef = useRef(null);
  const chatReadyRef = useRef(false);
  const sentSinceReadyRef = useRef(false); // this tab sent a message since the chat last became ready
  const stopRequestedRef = useRef(false); // the user pressed Stop and the server has not answered yet
  const messageQueueRef = useRef([]); // [{ chatId, data, draftText, research, userMessage }] waiting for chat_ready
  const pendingStartRef = useRef(null); // { chatId, chatName, sent, everSent } until chat_ready
  const pendingStartTimerRef = useRef(null);
  const abandonedStartsRef = useRef(new Set()); // chats whose start we gave up on; deleted if the server still creates them
  const draftChatIdRef = useRef(null); // chat created by attaching a file, no message sent yet
  const draftSweepDoneRef = useRef(false);
  // A file-first draft left behind by a previous page load: the id in sessionStorage, but only when
  // nobody has touched it for a while ("Duplicate tab" copies sessionStorage, and the original tab's live
  // draft must not be taken for a leftover). null if none. Read once, before the URL effect can act on it:
  // switch_chat for a draft id would make the server create a real, empty chat. Cleared when the sweep ends.
  const leftoverDraftRef = useRef(undefined);
  if (leftoverDraftRef.current === undefined) {
    const stored = readDraft();
    leftoverDraftRef.current = stored && isStale(stored) ? stored.chatId : null;
    // A record that is still fresh belongs to a live page (or is its copy): this load never sweeps it, and
    // must not keep the copy around to sweep it on a later reload either.
    if (stored && !leftoverDraftRef.current) clearDraft(stored.chatId);
  }
  const namePendingRef = useRef(null); // chat id waiting for its server-generated title
  const listFallbackTimerRef = useRef(null); // the one delayed chat-list refetch (see the 'message' case)
  const socketOpensRef = useRef(0); // sockets opened so far: every open after the first is a reconnect
  const resyncOnReadyRef = useRef(false); // a reconnect happened: refetch everything once the server says ready
  const setChatModelAsyncRef = useRef(null);
  const failStartRef = useRef(null);
  const userIdRef = useRef(null);
  const pendingModelRef = useRef(null); // { chatId, model, promise } applied right after chat_ready
  const draftModelRef = useRef(null);
  // Sticky model: the last model the user picked, remembered in this browser and
  // used for every new chat until they pick another one.
  const [preferredModel, setPreferredModel] = useState(() => readPreferredModel());
  const preferredModelRef = useRef(preferredModel);
  const rememberModel = useCallback((model) => {
    preferredModelRef.current = model || null;
    setPreferredModel(model || null);
    writePreferredModel(model);
  }, []);
  const readinessRef = useRef(null); // per-chat readiness of chats created on the client (uploads wait on it)
  if (readinessRef.current === null) readinessRef.current = createChatReadiness();
  const startResendTimerRef = useRef(null);
  const expectedUrlChatRef = useRef(null); // chat id we just navigated to ourselves
  const chatScrollRef = useRef(null);
  const inputRef = useRef(null);
  const autocompleteDebounceRef = useRef(null);

  // Get user ID from authenticated user
  const getUserId = () => {
    if (user && user.id) {
      return user.id;
    }
    // Fallback (should not happen if auth is working)
    console.warn('No authenticated user, cannot get user ID');
    return null;
  };

  const setChatReadyState = useCallback((value) => {
    chatReadyRef.current = value;
    setChatReady(value);
  }, []);

  /**
   * Send the pending start_chat if the socket is open and tools are loaded.
   * Safe to call repeatedly; each pending chat is sent at most once per connection.
   */
  const clearStartResend = useCallback(() => {
    if (startResendTimerRef.current) {
      clearTimeout(startResendTimerRef.current);
      startResendTimerRef.current = null;
    }
  }, []);

  const trySendPendingStart = useCallback(() => {
    const pending = pendingStartRef.current;
    const sock = socket.current;
    if (!pending || pending.sent || !sock || sock.readyState !== WebSocket.OPEN || !toolsReadyRef.current) {
      return false;
    }
    const sendStart = (target) =>
      target.send(
        JSON.stringify({
          type: 'start_chat',
          data: { chat_id: pending.chatId, chat_name: pending.chatName },
        })
      );
    pending.sent = true;
    pending.everSent = true;
    sendStart(sock);
    // Re-send while nothing acknowledges it (see START_RESEND_DELAYS_MS).
    clearStartResend();
    let attempt = 0;
    const scheduleResend = () => {
      if (attempt >= START_RESEND_DELAYS_MS.length) return;
      startResendTimerRef.current = setTimeout(() => {
        startResendTimerRef.current = null;
        if (pendingStartRef.current !== pending) return; // acknowledged, failed or cancelled meanwhile
        const current = socket.current;
        if (current && current.readyState === WebSocket.OPEN && toolsReadyRef.current) sendStart(current);
        attempt += 1;
        scheduleResend();
      }, START_RESEND_DELAYS_MS[attempt]);
    };
    scheduleResend();
    return true;
  }, [clearStartResend]);

  const clearStartTimer = useCallback(() => {
    if (pendingStartTimerRef.current) {
      clearTimeout(pendingStartTimerRef.current);
      pendingStartTimerRef.current = null;
    }
    clearStartResend();
  }, [clearStartResend]);

  const setDraft = useCallback((id) => {
    draftChatIdRef.current = id;
    setDraftChatId(id);
    if (id) writeDraft(id);
    else clearDraft();
  }, []);

  /**
   * Give up on the start that is waiting for chat_ready. Drops its queued message and hands back
   * what the user typed so the caller can put it back in the composer. Returns null if nothing was pending.
   * `maybeCreated`: the server may still create the chat (we sent start_chat); it is deleted when
   * its late chat_ready arrives.
   */
  const cancelPendingStart = useCallback(
    ({ maybeCreated = true, reason = null } = {}) => {
      const pending = pendingStartRef.current;
      if (!pending) return null;
      clearStartTimer();
      const queued = messageQueueRef.current.filter((q) => q.chatId === pending.chatId);
      messageQueueRef.current = messageQueueRef.current.filter((q) => q.chatId !== pending.chatId);
      if (pending.everSent && maybeCreated) abandonedStartsRef.current.add(pending.chatId);
      pendingStartRef.current = null;
      const pm = pendingModelRef.current;
      const model = pm && pm.chatId === pending.chatId ? pm.model : null;
      // Uploads waiting on this chat are rejected now, with the failure reason if there is one.
      readinessRef.current.reject(pending.chatId, reason || 'Cancelled', reason ? 'failed' : 'cancelled');
      setLocalChats((prev) => {
        if (!prev[pending.chatId]) return prev;
        const next = { ...prev };
        delete next[pending.chatId];
        return next;
      });
      const pendingUserId = userIdRef.current;
      if (pendingUserId) {
        queryClient.setQueryData(qk.chats.active(pendingUserId), (list) => removeOptimisticRow(list, pending.chatId));
      }
      if (namePendingRef.current === pending.chatId) namePendingRef.current = null;
      const first = queued[0];
      return { chatId: pending.chatId, text: first ? first.draftText : '', research: first ? first.research : false, model };
    },
    [clearStartTimer, queryClient]
  );

  /** Put what the user typed back in the composer after a start was cancelled. */
  const restoreComposer = useCallback((info) => {
    if (!info) return;
    if (info.text) {
      setInputValue((prev) => (prev.trim() ? `${info.text}\n${prev}` : info.text));
      setCursorPosition(info.text.length);
    }
    if (info.research) setResearchMode(true);
    if (info.model) {
      draftModelRef.current = info.model;
      setDraftModel(info.model);
    }
  }, []);

  /** Delete a chat that only exists because a file was attached, if no message was ever sent in it. */
  const discardDraft = useCallback(
    (chatId) => {
      if (!chatId || draftChatIdRef.current !== chatId) return;
      setDraft(null);
      const pending = pendingStartRef.current;
      if (pending && pending.chatId === chatId) {
        cancelPendingStart(); // deleted on its late chat_ready if the server did create it
        return;
      }
      const userId = userIdRef.current;
      if (userId) deleteChat(userId, chatId).catch(() => {});
    },
    [cancelPendingStart, setDraft]
  );

  /** Reset every piece of per-chat state to the empty "new chat" state. Does not navigate. */
  const resetChatState = useCallback(() => {
    discardDraft(draftChatIdRef.current);
    clearStartTimer();
    if (currentChatIdRef.current) readinessRef.current.forget(currentChatIdRef.current);
    currentChatIdRef.current = null;
    expectedUrlChatRef.current = null;
    pendingStartRef.current = null;
    pendingModelRef.current = null;
    draftModelRef.current = null;
    messageQueueRef.current = [];
    setCurrentChatId(null);
    setLocalChatName('');
    setDraftModel(null);
    setChatMessages([]);
    setChatReady(false);
    chatReadyRef.current = false;
    setStartPending(false);
    setIsTyping(false);
    setIsLoadingChat(false);
    setEstimatedTokens(0);
    setTokenUsage(EMPTY_USAGE);
    setResearchMode(false);
    setAttachedFiles([]);
    setRenamingChatId(null);
    setRenameValue('');
  }, [discardDraft, clearStartTimer]);

  /**
   * A chat start failed (error frame or timeout): back to the empty state at /chat, the user's text
   * back in the composer, and the reason shown in the inline notice.
   */
  const failPendingStart = useCallback(
    (message, { maybeCreated = true } = {}) => {
      const info = cancelPendingStart({ maybeCreated, reason: message });
      if (!info) return false;
      resetChatState();
      restoreComposer(info);
      setComposerNotice(message);
      navigate('/chat', { replace: true });
      setTimeout(() => inputRef.current && inputRef.current.focus(), 0);
      return true;
    },
    [cancelPendingStart, resetChatState, restoreComposer, navigate]
  );

  /**
   * Create a chat: generate its id, replace the URL with it and send start_chat as soon as the
   * connection allows. Only called when the user commits to the chat (first message or first attached
   * file). The URL is replaced rather than pushed so Back never lands on a half-created chat.
   * The name is always the server default; the server titles the chat after the first exchange.
   */
  const startChat = useCallback(
    ({ draft = false } = {}) => {
      const chatId = generateChatId();
      currentChatIdRef.current = chatId;
      expectedUrlChatRef.current = chatId;
      pendingStartRef.current = { chatId, chatName: DEFAULT_CHAT_NAME, sent: false, everSent: false };
      readinessRef.current.begin(chatId);
      clearStartTimer();
      pendingStartTimerRef.current = setTimeout(() => {
        if (failStartRef.current) failStartRef.current(START_TIMEOUT_MESSAGE, { maybeCreated: true });
      }, START_TIMEOUT_MS);
      // The model picked in the empty state, else the sticky one from earlier chats.
      const sticky = preferredModelRef.current;
      const stickyUsable =
        sticky && sticky !== defaultModel && availableModels.some((m) => m.id === sticky);
      const startModel = draftModelRef.current || (stickyUsable ? sticky : null);
      if (startModel) {
        pendingModelRef.current = { chatId, model: startModel, promise: null };
        setCurrentModel(startModel);
      }
      draftModelRef.current = null;
      setDraftModel(null);
      setComposerNotice(null);
      setCurrentChatId(chatId);
      setLocalChatName(DEFAULT_CHAT_NAME);
      setDraft(draft ? chatId : null);
      setChatReadyState(false);
      setStartPending(true);
      setEstimatedTokens(0);
      setTokenUsage(EMPTY_USAGE);
      navigate(`/chat/${chatId}`, { replace: true });
      trySendPendingStart();
      return chatId;
    },
    [navigate, trySendPendingStart, clearStartTimer, setDraft, setChatReadyState, defaultModel, availableModels]
  );

  const uploadFile = async (file) => {
    // Add file to list with uploading status
    const fileId = `temp-${Date.now()}-${Math.random()}`;
    const fileEntry = { id: fileId, name: file.name, size: file.size, uploading: true, error: null, file_id: null };
    setAttachedFiles(prev => [...prev, fileEntry]);

    const fail = (message) =>
      setAttachedFiles(prev => prev.map(f => (f.id === fileId ? { ...f, uploading: false, error: message } : f)));

    const problem = attachmentProblem(file);
    if (problem) {
      fail(problem);
      return;
    }

    try {
      const userId = getUserId();
      if (!userId) {
        console.error('Cannot upload file: user not authenticated');
        fail('Not signed in');
        return;
      }

      // Uploads need a chat id. Attaching a file is the user committing to a chat, so create it now.
      let chatId = currentChatIdRef.current;
      if (!chatId) {
        if (connectionStatus !== 'Connected') {
          fail('Not connected');
          setComposerNotice('Not connected. Reconnect to attach files.');
          return;
        }
        chatId = startChat({ draft: true });
      }
      // A chat created by this attach (or by an earlier one still starting) is waited for: the wait settles
      // as soon as chat_ready was handled, whether that happened before or after this point, and is
      // rejected when the start fails, is cancelled or times out. An existing chat does not wait.
      try {
        await readinessRef.current.wait(chatId);
      } catch (startError) {
        fail(startError && startError.code === 'cancelled' ? 'Cancelled' : (startError && startError.message) || 'Could not start the chat');
        return;
      }
      if (currentChatIdRef.current !== chatId) {
        fail('Cancelled');
        return;
      }

      // The file becomes a document tied to this chat; its id is what the message send carries as file_id.
      const uploadResult = await uploadChatAttachment(chatId, file);
      setAttachedFiles(prev => prev.map(f =>
        f.id === fileId ? {
          ...f,
          uploading: false,
          file_id: uploadResult.id,
          kind: uploadResult.kind,
          kept: uploadResult.kept === true,
          description: uploadResult.description
        } : f
      ));
    } catch (error) {
      console.error('Error uploading file:', error);
      fail((error && (error.detail || error.message)) || 'Upload failed');
    }
  };

  const handleFileChange = (event) => {
    Array.from(event.target.files).forEach(uploadFile);
    // Clear input so same file can be selected again
    event.target.value = '';
  };

  const handleDrop = (event) => {
    event.preventDefault();
    setIsDragging(false);
    Array.from(event.dataTransfer.files).forEach(uploadFile);
  };

  const handleDragOver = (event) => {
    event.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (event) => {
    event.preventDefault();
    // Ignore leave events fired when moving between children of the composer.
    if (event.currentTarget.contains(event.relatedTarget)) return;
    setIsDragging(false);
  };

  const removeAttachment = (fileId) => {
    const remaining = attachedFiles.filter(f => f.id !== fileId);
    setAttachedFiles(remaining);
    // Removing the last attachment of a file-first draft abandons it: delete the empty chat.
    const draft = draftChatIdRef.current;
    if (draft && remaining.length === 0 && currentChatIdRef.current === draft) {
      resetChatState();
      navigate('/chat', { replace: true });
    }
  };

  /**
   * "New chat": cancel a start that is still waiting for the server (its text goes back to the
   * composer), reset local state and show the empty state at /chat. Always works.
   * Nothing is sent to the server; the chat is created when the first message is sent.
   */
  const handleNewChat = useCallback(({ skipNavigate = false } = {}) => {
    const info = cancelPendingStart();
    resetChatState();
    restoreComposer(info);
    setComposerNotice(null);
    if (!skipNavigate) navigate('/chat');
    if (isMobile) {
      setMobileLeftDrawerOpen(false);
    }
    setTimeout(() => inputRef.current && inputRef.current.focus(), 0);
  }, [navigate, isMobile, cancelPendingStart, resetChatState, restoreComposer]);
  const handleNewChatRef = useRef(null);
  handleNewChatRef.current = handleNewChat;

  const loadChatHistory = async (chatId) => {
    let loaded = false;
    try {
      setIsLoadingChat(true);
      
      // Add timeout to prevent infinite hang
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 10000); // 10 second timeout
      const response = await fetch(apiUrl(`/api/chats/${chatId}/messages`), {
        headers: getAuthHeaders(),
        signal: controller.signal
      });
      clearTimeout(timeout);
      
      if (currentChatIdRef.current !== chatId) return; // user moved on while this was loading
      if (response.ok) {
        const data = await response.json();
        if (currentChatIdRef.current !== chatId) return;
        
        // Transform backend messages to UI format
        // Use startTransition to prevent blocking the UI when loading many messages
        loaded = true;
        startTransition(() => {
          // A replayed approval request may have arrived before this fetch returned: keep it.
          setChatMessages(prev => withPendingApprovals(buildMessagesFromHistory(data.messages), prev, chatId));
          setIsLoadingChat(false); // same commit as the messages, so aria-busy covers the swap
        });
      } else {
        console.error('Loading chat history failed:', response.status);
        setChatMessages([{ role: 'error', text: 'Failed to load chat history. Please try again.' }]);
      }
    } catch (error) {
      if (currentChatIdRef.current !== chatId) return; // late failure for a chat the user already left
      const timedOut = error.name === 'AbortError';
      console.error(timedOut ? 'Loading chat history timed out after 10 seconds' : 'Error loading chat history:', error);
      // Replace (not append to, and never clear) the transcript so the error stays visible.
      setChatMessages([
        {
          role: 'error',
          text: timedOut
            ? 'Failed to load chat history (timeout). Please try again.'
            : 'Failed to load chat history. Please try again.',
        },
      ]);
    } finally {
      // On success the transition above clears the flag together with the messages.
      if (currentChatIdRef.current === chatId && !loaded) setIsLoadingChat(false);
    }
  };

  const handleSwitchChat = async (chatId) => {
    // Don't switch if already on this chat
    if (currentChatId === chatId) {
      return;
    }

    // Leaving a chat whose start is still pending cancels it (text back in the composer);
    // leaving an empty file-first draft deletes it.
    const info = cancelPendingStart();
    if (draftChatIdRef.current && draftChatIdRef.current !== chatId) discardDraft(draftChatIdRef.current);
    restoreComposer(info);
    setComposerNotice(null);
    clearStartTimer();

    if (currentChatIdRef.current && currentChatIdRef.current !== chatId) {
      readinessRef.current.forget(currentChatIdRef.current);
    }
    currentChatIdRef.current = chatId;
    expectedUrlChatRef.current = chatId;
    pendingStartRef.current = null;
    pendingModelRef.current = null;
    messageQueueRef.current = [];
    setCurrentChatId(chatId);
    setLocalChatName('');
    setStartPending(false);
    setIsTyping(false);
    setChatMessages([]); // don't leave the previous chat under the loader
    setChatReadyState(false); // Mark chat as NOT ready until server confirms
    setEstimatedTokens(0); // Reset estimated tokens (will be set by history estimate)
    setTokenUsage(EMPTY_USAGE);
    setAttachedFiles([]);
    setRenamingChatId(null);

    // Navigate to the chat URL
    navigate(`/chat/${chatId}`);

    // Load chat history for existing chat
    await loadChatHistory(chatId);

    // Close mobile drawer after switching chat
    if (isMobile) {
      setMobileLeftDrawerOpen(false);
    }

    // Send switch_chat message to server
    if (socket.current && socket.current.readyState === WebSocket.OPEN && toolsReady) {
      socket.current.send(JSON.stringify({
        type: 'switch_chat',
        data: { chat_id: chatId },
      }));
    }
  };

  const handleRenameChat = async (chatId, newName) => {
    const userId = getUserId();
    if (!userId) {
      console.error('Cannot rename chat: user not authenticated');
      return;
    }
    try {
      // The sidebar row updates at once; it goes back to the old name if the server refuses.
      await renameChatMutation.mutateAsync({ chatId, name: newName });
      setRenamingChatId(null);
      setRenameValue('');
    } catch (error) {
      console.error('Error renaming chat:', error);
    }
  };

  const forgetLocalChat = (chatId) =>
    setLocalChats((prev) => {
      if (!prev[chatId]) return prev;
      const next = { ...prev };
      delete next[chatId];
      return next;
    });

  const handleDeleteChat = async (chatId) => {
    try {
      await deleteChatMutation.mutateAsync({ chatId });
      forgetLocalChat(chatId);

      // If we deleted the current chat, go back to the empty new-chat state (nothing is created)
      if (currentChatId === chatId) {
        handleNewChat();
      }
    } catch (error) {
      console.error('Error deleting chat:', error);
    }
  };

  const confirmDeleteChat = async () => {
    const chatId = deleteTarget;
    if (!chatId) return;
    setDeleting(true);
    await handleDeleteChat(chatId);
    setDeleting(false);
    setDeleteTarget(null);
  };

  const handleArchiveChat = async (chatId) => {
    try {
      await archiveChatMutation.mutateAsync({ chatId });
      forgetLocalChat(chatId);

      // If we archived the current chat, go back to the empty new-chat state
      if (currentChatId === chatId) {
        handleNewChat();
      }
    } catch (error) {
      console.error('Error archiving chat:', error);
    }
  };

  const handleUnarchiveChat = async (chatId) => {
    try {
      await unarchiveChatMutation.mutateAsync({ chatId });
    } catch (error) {
      console.error('Error unarchiving chat:', error);
    }
  };

  // True while on any /chat route — used so chat-id URL changes do not reconnect WS.
  const isOnChatRoute = location.pathname.startsWith('/chat');
  // The Tasks page shares the shell and the one chat socket: scheduled-task resource events and chat
  // list updates keep arriving there, and moving between /chat and /tasks does not reconnect.
  const isOnTasksRoute = location.pathname.startsWith('/tasks');
  // The Brain page also stays on the socket, for `knowledge` resource events (they keep the map fresh).
  const isOnBrainRoute = location.pathname.startsWith('/brain');
  const isOnDocumentsRoute = location.pathname.startsWith('/documents');
  const socketWanted = isOnChatRoute || isOnTasksRoute || isOnBrainRoute || isOnDocumentsRoute;

  // Keep refs in sync for WebSocket handlers (avoid stale closures).
  useEffect(() => {
    toolsReadyRef.current = toolsReady;
  }, [toolsReady]);
  useEffect(() => {
    currentChatIdRef.current = currentChatId;
  }, [currentChatId]);
  useEffect(() => {
    userIdRef.current = (user && user.id) || null;
  }, [user]);
  const sessionUserId = (user && user.id) || null;
  useEffect(() => {
    // A new session (login, logout, other account) is not a reconnect: its first socket must not resync.
    socketOpensRef.current = 0;
    resyncOnReadyRef.current = false;
  }, [sessionUserId]);
  useEffect(() => {
    setChatModelAsyncRef.current = setChatModelMutation.mutateAsync;
  }, [setChatModelMutation.mutateAsync]);
  useEffect(() => {
    failStartRef.current = failPendingStart;
  }, [failPendingStart]);

  // While a file-first draft is active in this page, keep its record fresh so another page (a duplicated
  // tab) can tell it is alive. When the page goes away the record is marked abandoned at once, so a reload
  // sweeps the draft without waiting for the record to age.
  useEffect(() => {
    if (!draftChatId) return undefined;
    const touch = () => {
      if (draftChatIdRef.current === draftChatId) writeDraft(draftChatId);
    };
    const onPageHide = (event) => {
      if (!event.persisted && draftChatIdRef.current === draftChatId) writeDraft(draftChatId, 0);
    };
    const onPageShow = (event) => {
      if (event.persisted) touch();
    };
    const timer = setInterval(touch, DRAFT_HEARTBEAT_MS);
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('pageshow', onPageShow);
    return () => {
      clearInterval(timer);
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('pageshow', onPageShow);
    };
  }, [draftChatId]);

  // Unmount: drop timers; an empty file-first draft is deleted.
  useEffect(
    () => () => {
      clearStartTimer();
      clearTimeout(listFallbackTimerRef.current);
      listFallbackTimerRef.current = null;
      if (draftChatIdRef.current) discardDraft(draftChatIdRef.current);
    },
    [clearStartTimer, discardDraft]
  );

  // After a reload: delete a file-first draft left over from the previous page load if it is still empty.
  useEffect(() => {
    const userId = user && user.id;
    if (!userId || draftSweepDoneRef.current) return;
    draftSweepDoneRef.current = true;
    const stored = leftoverDraftRef.current;
    if (!stored || stored === draftChatIdRef.current) {
      leftoverDraftRef.current = null;
      return;
    }
    const forget = () => {
      clearDraft(stored);
      // Done: a later visit to this id in the same page load is an ordinary navigation again.
      if (leftoverDraftRef.current === stored) leftoverDraftRef.current = null;
    };
    if (urlChatId === stored) navigate('/chat', { replace: true });
    (async () => {
      try {
        const response = await fetch(apiUrl(`/api/chats/${stored}/messages`), { headers: getAuthHeaders() });
        if (response.ok) {
          const data = await response.json();
          const visible = (data.messages || []).filter((m) => !(m.internal || m.message_type === 'internal'));
          if (visible.length === 0) await deleteChat(userId, stored);
        }
        forget();
      } catch (error) {
        console.warn('Could not check the leftover draft chat:', error);
        if (leftoverDraftRef.current === stored) leftoverDraftRef.current = null;
      }
    })();
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps -- runs once per page load

  // Scroll chat to bottom - optimized with debouncing to avoid blocking UI
  const scrollToBottom = useCallback(() => {
    if (chatScrollRef.current) {
      const scrollElement = chatScrollRef.current;
      // Use requestAnimationFrame for smoother scrolling without blocking the UI
      requestAnimationFrame(() => {
        scrollElement.scrollTop = scrollElement.scrollHeight;
      });
    }
  }, []);

  useEffect(() => {
    // Debounce scrolling to avoid excessive operations during rapid message updates
    const scrollTimer = setTimeout(() => {
      scrollToBottom();
    }, 50); // 50ms debounce
    
    return () => clearTimeout(scrollTimer);
  }, [chatMessages.length, scrollToBottom]); // Only re-run when message count changes

  // Fetch resources and prompts early (not just on chat route)
  useEffect(() => {
    const fetchResourcesAndPrompts = async () => {
      try {
        const resourcesResponse = await fetch(apiUrl('/api/resources'));
        if (!resourcesResponse.ok) {
          console.error('Resources API failed:', resourcesResponse.status);
          return;
        }
        const resourcesData = await resourcesResponse.json();
        setResources(resourcesData);

        const promptsResponse = await fetch(apiUrl('/api/prompts'));
        if (!promptsResponse.ok) {
          console.error('Prompts API failed:', promptsResponse.status);
          return;
        }
        const promptsData = await promptsResponse.json();
        setPrompts(promptsData);
      } catch (error) {
        console.error('Error fetching resources/prompts:', error);
      }
    };

    fetchResourcesAndPrompts();
  }, []); // Fetch once on mount

  // WebSocket setup - connect only when on chat route
  useEffect(() => {
    // Only connect on the chat and tasks routes. Depend on socketWanted (boolean),
    // not the full pathname — otherwise every new/switched chat_id reconnects WS,
    // races start_chat with switch_chat, and surfaces "memory not set".
    if (!socketWanted) {
      return;
    }

    // Always prefer the latest access token from storage so refreshed JWTs are used
    // even if this effect's closure was created before AuthProvider updated `token`.
    const getLatestToken = () => localStorage.getItem('access_token') || token || null;
    const latestToken = getLatestToken();
    if (!latestToken) {
      console.warn('No access token available; skipping WebSocket connection');
      setConnectionStatus('Disconnected');
      setReconnectionError('Please log in again to connect to chat.');
      return;
    }

    // Connect when entering chat route (direct to API host — no CRA proxy)
    const wsUrl = getChatWsUrl(latestToken);
    
    socket.current = new ReconnectingWebSocket(wsUrl, null, {reconnectInterval: 3000});
    let authRefreshInFlight = false;

    socket.current.onopen = () => {
      // Resource events are delivered at most once: after a reconnect something may have been missed, so
      // everything is refetched once the server reports `ready` on the new connection (that frame comes
      // after authentication, so nothing that happens later can slip through the gap).
      socketOpensRef.current += 1;
      if (socketOpensRef.current > 1) resyncOnReadyRef.current = true;
      setConnectionStatus('Connected');
      setReconnectionAttempts(0);
      setReconnectionError(null);
      // A start_chat that was not acknowledged on the previous connection is sent again.
      if (pendingStartRef.current) {
        pendingStartRef.current.sent = false;
      }

      // Send connect with the freshest token (may have been refreshed since socket creation)
      const connectToken = getLatestToken();
      const connectMessage = {
        type: 'connect',
        data: {
          token: connectToken, // JWT token for authentication
        },
      };
      socket.current.send(JSON.stringify(connectMessage));
      
      // If we have a current chat ID when reconnecting, re-establish after tools are ready.
      // Use refs — the onopen closure would otherwise freeze stale toolsReady=false.
      const activeChatId = currentChatIdRef.current;
      if (activeChatId) {
        const recheckInterval = setInterval(() => {
          if (toolsReadyRef.current && socket.current?.readyState === WebSocket.OPEN) {
            clearInterval(recheckInterval);
            const chatId = currentChatIdRef.current;
            if (!chatId) return;
            setChatReadyState(false);
            if (pendingStartRef.current && pendingStartRef.current.chatId === chatId) {
              // Chat does not exist on the server yet: create it instead of switching to it.
              trySendPendingStart();
              return;
            }
            socket.current.send(JSON.stringify({
              type: 'switch_chat',
              data: { chat_id: chatId },
            }));
          }
        }, 100);
        setTimeout(() => clearInterval(recheckInterval), 30000);
      }
    };

    socket.current.onclose = () => {
      setConnectionStatus('Disconnected');
    };

    socket.current.onconnecting = () => {
      setConnectionStatus('Connecting...');
    };

    socket.current.onmessage = (event) => {
      const data = JSON.parse(event.data);

      // Server push about stored resources. It carries chat_id null, so it is handled before the
      // chat-id filter below and can never be dropped by it.
      if (data.type === 'resource_event') {
        applyResourceEvent(queryClient, data, { userId: userIdRef.current });
        // The open chat was deleted in another tab or device: leave it instead of showing a
        // transcript that no longer exists.
        const ev = data.data || {};
        if (ev.resource === 'chat' && ev.action === 'deleted' && ev.id && ev.id === currentChatIdRef.current) {
          handleNewChatRef.current?.();
        }
        return;
      }
      
      // Validate message metadata for chat-specific messages
      const messageChatId = data.chat_id;
      const isGlobalMessage = ['session_info', 'ready', 'chat_ready', 'tool_loading_progress'].includes(data.type);
      
      // Use ref — onmessage closes over the chat id from socket connect time, so after
      // New Chat the stale id would drop replies and leave "Sparky is thinking..." stuck.
      const activeChatId = currentChatIdRef.current;
      // With no active chat (new-chat state) replies for a chat we left are dropped too.
      // An error for a refused/failed start_chat must reach the handler whatever chat id it carries.
      const startErrorPending =
        data.type === 'error' && pendingStartRef.current && pendingStartRef.current.everSent;
      if (messageChatId && messageChatId !== activeChatId && !isGlobalMessage && !startErrorPending) {
        console.warn(`Ignoring message for chat ${messageChatId}, current chat is ${activeChatId}`);
        return;
      }
      
      switch (data.type) {
        case 'session_info':
          // Session info no longer needed - connection is established
          break;
        
        case 'tool_loading_progress':
          // Update tool loading progress
          setToolsLoading(prev => {
            const existing = prev.find(t => t.tool_name === data.data.tool_name);
            if (existing) {
              return prev.map(t => 
                t.tool_name === data.data.tool_name 
                  ? { ...t, status: data.data.status, message: data.data.message }
                  : t
              );
            } else {
              return [...prev, data.data];
            }
          });
          break;
        
        case 'ready':
          // Tools are ready, hide splash screen
          setToolsReady(true);
          toolsReadyRef.current = true;
          setTotalTools(data.data.tools_loaded);
          if (resyncOnReadyRef.current) {
            resyncOnReadyRef.current = false;
            // The model list is static per deploy and expensive to rebuild: everything else is refetched.
            queryClient.invalidateQueries({ predicate: (query) => query.queryKey[0] !== qk.models()[0] });
          }
          
          // Refetch resources and prompts now that tools are loaded
          const refetchResourcesAndPrompts = async () => {
            try {
              const resourcesResponse = await fetch(apiUrl('/api/resources'));
              if (resourcesResponse.ok) {
                const resourcesData = await resourcesResponse.json();
                setResources(resourcesData);
              }

              const promptsResponse = await fetch(apiUrl('/api/prompts'));
              if (promptsResponse.ok) {
                const promptsData = await promptsResponse.json();
                setPrompts(promptsData);
              }
            } catch (error) {
              console.error('Error refetching resources/prompts:', error);
            }
          };
          refetchResourcesAndPrompts();

          // Reconnect re-bind is handled by the onopen interval (avoids dual switch_chat).
          
          // A chat created before the connection was usable (first message sent while connecting).
          trySendPendingStart();
          break;
        
        case 'chat_ready': {
          // Chat is ready for messages
          const readyChatId = data.data.chat_id;
          // A chat whose start we gave up on was still created by the server: remove the empty chat.
          if (readyChatId && abandonedStartsRef.current.has(readyChatId)) {
            abandonedStartsRef.current.delete(readyChatId);
            const abandonedUserId = getUserId();
            if (abandonedUserId) deleteChat(abandonedUserId, readyChatId).catch(() => {});
            break;
          }
          // The chat exists on the server: anything waiting on it (uploads) can go, even if the user has
          // already moved on (that upload then sees the chat changed and stops).
          if (readyChatId) readinessRef.current.markReady(readyChatId);
          // Only act on the chat we are in (or are starting). A late chat_ready for a chat we have
          // left, or one that arrives when there is no current chat, is ignored.
          if (!readyChatId || readyChatId !== currentChatIdRef.current) {
            break;
          }
          if (pendingStartRef.current && pendingStartRef.current.chatId === readyChatId) {
            clearStartTimer();
            pendingStartRef.current = null;
            setStartPending(false);
          }
          sentSinceReadyRef.current = false;
          setChatReadyState(true); // Mark chat as ready - messages can now be sent
          setIsLoadingChat(false); // Clear loading state
          if (data.data.model) {
            setCurrentModel(data.data.model);
            const readyUserId = userIdRef.current;
            if (readyUserId) {
              queryClient.setQueryData(qk.chats.active(readyUserId), (list) =>
                setModelInList(list, readyChatId, data.data.model)
              );
            }
          }

          // Apply the model picked before the chat existed, then flush queued messages.
          // The queue is a ref and entries are removed before sending, so a duplicate chat_ready
          // (start_chat + switch_chat race) can never send a message twice.
          (async () => {
            const pm = pendingModelRef.current;
            if (pm && pm.chatId === readyChatId) {
              if (!pm.promise) {
                pm.promise = (async () => {
                  try {
                    await setChatModelAsyncRef.current({ chatId: readyChatId, model: pm.model });
                    setCurrentModel(pm.model);
                  } catch (error) {
                    console.error('Failed to apply selected model:', error);
                    setChatMessages((prev) => [
                      ...prev,
                      { role: 'status', text: 'Could not switch to the selected model. Using the default.' },
                    ]);
                  }
                })();
              }
              await pm.promise;
              if (pendingModelRef.current === pm) pendingModelRef.current = null;
            }
            if (currentChatIdRef.current !== readyChatId) return;
            const queued = messageQueueRef.current.filter((q) => q.chatId === readyChatId);
            if (queued.length === 0) return;
            messageQueueRef.current = messageQueueRef.current.filter((q) => q.chatId !== readyChatId);
            sentSinceReadyRef.current = true;
            queued.forEach((queuedMsg) => {
              socket.current.send(JSON.stringify({ type: 'message', data: queuedMsg.data }));
            });
            setIsTyping(true);
          })();
          break;
        }

        case 'message':
          setIsTyping(false); // Stop typing on actual message
          stopRequestedRef.current = false;
          {
            const replyText = (data.data && data.data.text) || '';
            // The server titles a new chat after the first reply, asynchronously, and says so with
            // chat resource events. In case none arrives (older server, lost event) the list is refetched
            // once now and once more a few seconds later; a rename that lands later is picked up by the
            // events or the next focus refetch.
            if (namePendingRef.current && namePendingRef.current === currentChatIdRef.current) {
              namePendingRef.current = null;
              const refreshUserId = userIdRef.current;
              if (refreshUserId) {
                queryClient.invalidateQueries({ queryKey: qk.chats.all(refreshUserId) });
                clearTimeout(listFallbackTimerRef.current);
                listFallbackTimerRef.current = setTimeout(
                  () => queryClient.invalidateQueries({ queryKey: qk.chats.all(refreshUserId) }),
                  CHAT_LIST_FALLBACK_MS
                );
              }
            }
            // Empty model replies still clear thinking; show a visible placeholder.
            // A reply already in the loaded history (this tab opened the chat while the turn ended) is not added twice.
            setChatMessages(prev => isDuplicateReply(prev, replyText) ? prev : [...prev, {
              role: 'bot',
              text: replyText.trim()
                ? replyText
                : '(No text in model response — try again or ask a more specific question.)',
            }]);
          
            // Set last bot message for speech synthesis (strip markdown for better TTS)
            // Use startTransition to prevent blocking the UI for long messages
            startTransition(() => {
              const textForSpeech = stripMarkdown(replyText);
              setLastBotMessage(textForSpeech);
            });
          
            // Always play sound when message arrives
            playSound('message');
          
            // Show notification if window is not focused
            if (!document.hasFocus() && replyText) {
              showNotification('Sparky responded', {
                body: replyText.substring(0, 100) + (replyText.length > 100 ? '...' : ''),
                tag: 'sparky-message',
                requireInteraction: false,
              });
            }
          }
          break;
          
        case 'tool_use':
          // Add tool_use message - will be paired when tool_result arrives
          setChatMessages(prev => [...prev, toolUseEntry(data.data)]);
          setToolUses(prev => [...prev, data.data]);
          break;
          
        case 'tool_result':
          // Pair with its tool_use (by call id, else by tool name)
          setChatMessages(prev => pairToolResult(prev, toolResultEntry(data.data)));
          setToolResults(prev => [...prev, data.data]);
          break;
          
        case 'thought':
          setChatMessages(prev => [...prev, thoughtEntry(data.data)]);
          break;
          
        case 'status':
          if (isRunningStatus(data)) {
            // This tab opened a chat whose turn is still running (reconnect, reload, switch): show
            // "working"; the reply (and any further tool frames) arrive as usual.
            setIsTyping(true);
            break;
          }
          if (isIdleStatus(data)) {
            // No turn is running in this chat (reply to opening it, or to a stop with nothing to stop): clear a
            // stale "working". Skipped when this tab sent a message after the chat became ready: the server sent
            // this frame before it saw that message, so it says nothing about that turn (unless Stop asked).
            if (!sentSinceReadyRef.current || stopRequestedRef.current) setIsTyping(false);
            stopRequestedRef.current = false;
            break;
          }
          setIsTyping(false); // Stop typing on status
          stopRequestedRef.current = false;
          {
            // A stopped turn shows a small "Stopped" marker; other notices show their own text.
            const stoppedText = cancelledStatusText(data);
            setChatMessages(prev => [...prev, { role: 'status', text: stoppedText || data.data.message }]);
          }
          break;
          
        case 'error':
          setIsTyping(false); // Stop typing on error
          {
            const errMsg = data?.data?.message || '';
            const isAuthError = /invalid or expired authentication token|authentication token is required/i.test(
              errMsg
            );
            if (isAuthError && !authRefreshInFlight) {
              authRefreshInFlight = true;
              console.warn('WebSocket auth failed; refreshing access token...');
              setConnectionStatus('Reconnecting...');
              setReconnectionError('Session expired — refreshing credentials…');
              (async () => {
                try {
                  const refreshed = await refreshAccessToken();
                  if (refreshed) {
                    // Closing triggers ReconnectingWebSocket reconnect; effect also
                    // re-runs when `token` state updates after a successful refresh.
                    if (socket.current) {
                      socket.current.close();
                    }
                  } else {
                    setReconnectionError('Session expired. Please log in again.');
                    logout();
                  }
                } catch (refreshErr) {
                  console.error('Token refresh failed:', refreshErr);
                  setReconnectionError('Session expired. Please log in again.');
                  logout();
                } finally {
                  authRefreshInFlight = false;
                }
              })();
              break;
            }
            // The server answered a start_chat with an error instead of chat_ready: that start failed.
            const failedPending = pendingStartRef.current;
            if (failedPending && failedPending.everSent) {
              failStartRef.current(errMsg || START_ERROR_FALLBACK, { maybeCreated: false });
              playSound('error');
              break;
            }
          }
          setChatMessages(prev => [...prev, { role: 'error', text: data.data.message }]);
          playSound('error');
          break;
        
        case 'approval_request': {
          // The agent paused and waits for the user (also replayed on reload / chat switch).
          const entry = approvalEntryFromFrame(data, activeChatId);
          if (!entry) break;
          setIsTyping(false); // waiting for the user is not "thinking"
          setChatMessages(prev => upsertApproval(prev, entry));
          playSound('notification');
          if (!document.hasFocus()) {
            showNotification('Sparky needs your approval', {
              body: 'Sparky wants to run a command.',
              tag: 'sparky-approval',
              requireInteraction: false,
            });
          }
          break;
        }

        case 'approval_resolved':
          // Decided in any tab, expired, or replaced by a new message: close the card.
          setChatMessages(prev => applyApprovalResolved(prev, data));
          if (resumesTurn(data.data && data.data.resolution)) setIsTyping(true); // the agent carries on
          break;

        case 'token_usage':
          // Update token usage display
          setTokenUsage({
            input_tokens: data.data.input_tokens || 0,
            output_tokens: data.data.output_tokens || 0,
            total_tokens: data.data.total_tokens || 0,
            cached_tokens: data.data.cached_tokens
          });
          break;
        
        case 'user_message': {
          // A user message sent into the open chat from outside this tab (an MCP client). The chat-id
          // filter above already dropped other chats; it is checked again so a frame without a chat
          // can never land in whatever chat is open. Nothing else is touched: no first-message flow, no
          // readiness, no draft. The reply then arrives as the usual message/tool/thought frames.
          const entry = userMessageFromFrame(data, activeChatId);
          if (!entry) break;
          setChatMessages(prev => [...prev, entry]);
          setIsTyping(true); // the assistant is answering a turn this tab did not start
          break;
        }

        default:
          setChatMessages(prev => [...prev, { role: 'status', text: `Unknown: ${JSON.stringify(data)}` }]);
          break;
      }
    };

    socket.current.onerror = (error) => {
      console.error('WebSocket error:', error);
      setReconnectionAttempts(prevAttempts => prevAttempts + 1);
      setConnectionStatus('Error');
      if (reconnectionAttempts > 5) {
        setReconnectionError('Failed to reconnect after multiple attempts. Please check your connection.');
      }
    };

    return () => {
      if (socket.current) {
        socket.current.close();
      }
    };
  }, [socketWanted, token, refreshAccessToken, logout]); // eslint-disable-line react-hooks/exhaustive-deps -- Reconnect on chat/tasks-route enter/leave or auth change

  // Keep the current model only if the server still offers it, else fall back to the server default.
  useEffect(() => {
    if (!modelsData || !modelsData.default) return;
    const ids = (modelsData.models || []).map((m) => m.id);
    setCurrentModel((prev) => (prev && ids.includes(prev) ? prev : modelsData.default));
  }, [modelsData]);

  // Keep header model in sync with the selected chat metadata
  useEffect(() => {
    if (!currentChatId) {
      setCurrentModel(defaultModel);
      return;
    }
    const chat = userChats.find((c) => c.chat_id === currentChatId);
    if (chat?.model) {
      setCurrentModel(chat.model);
    }
  }, [currentChatId, userChats, defaultModel]);

  const handleApprovalDecision = useCallback((runId, approvalId, decisions) => {
    const sock = socket.current;
    if (!sock || sock.readyState !== WebSocket.OPEN) return;
    sock.send(JSON.stringify({
      type: 'approval_decision',
      data: { run_id: runId, approval_id: approvalId, decisions },
      chat_id: currentChatIdRef.current,
    }));
  }, []);

  const handleModelSelect = useCallback(async (nextModel) => {
    if (!nextModel) {
      return;
    }
    const chatId = currentChatIdRef.current;
    // New-chat state: remember the pick; it is applied right after the chat is created.
    if (!chatId) {
      rememberModel(nextModel);
      const value = nextModel === defaultModel ? null : nextModel;
      draftModelRef.current = value;
      setDraftModel(value);
      return;
    }
    if (nextModel === currentModel) {
      return;
    }
    // Chat created but start_chat not acknowledged yet: apply after chat_ready.
    if (pendingStartRef.current && pendingStartRef.current.chatId === chatId) {
      rememberModel(nextModel);
      pendingModelRef.current = { chatId, model: nextModel, promise: null };
      setCurrentModel(nextModel);
      return;
    }
    const previous = currentModel;
    setCurrentModel(nextModel);
    setModelUpdating(true);
    try {
      await setChatModelMutation.mutateAsync({ chatId, model: nextModel });
      rememberModel(nextModel);
      playSound?.('success');
    } catch (error) {
      console.error('Failed to update chat model:', error);
      setCurrentModel(previous);
      playSound?.('error');
      setChatMessages((prev) => [...prev, { role: 'error', text: error.message || 'Failed to switch model' }]);
    } finally {
      setModelUpdating(false);
    }
  }, [currentModel, defaultModel, playSound, rememberModel]); // eslint-disable-line react-hooks/exhaustive-deps

  // Handle URL changes: load the chat in the URL, or reset to the new-chat state on /chat.
  // expectedUrlChatRef marks ids we navigated to ourselves (startChat / handleSwitchChat)
  // so the state change and the URL change landing in different renders cannot clash.
  useEffect(() => {
    if (urlChatId) {
      if (leftoverDraftRef.current && urlChatId === leftoverDraftRef.current && draftChatIdRef.current !== urlChatId) {
        // The URL is the leftover draft of the previous page load: never open (switch_chat to) it.
        navigate('/chat', { replace: true });
        return;
      }
      if (expectedUrlChatRef.current === urlChatId) {
        expectedUrlChatRef.current = null;
      }
      if (urlChatId !== currentChatId && toolsReady) {
        handleSwitchChat(urlChatId);
      }
    } else if (isOnChatRoute && currentChatId && expectedUrlChatRef.current !== currentChatId) {
      handleNewChat({ skipNavigate: true });
    }
  }, [urlChatId, currentChatId, toolsReady]); // eslint-disable-line react-hooks/exhaustive-deps

  // A picked suggestion leaves the caret at the end of the composer text (all four, including the one
  // that only turns Research on).
  useEffect(() => {
    if (!suggestionFocusToken) return;
    const el = inputRef.current;
    if (!el) return;
    const focusAtEnd = () => {
      el.focus();
      const end = el.value.length;
      if (el.setSelectionRange) el.setSelectionRange(end, end);
    };
    focusAtEnd();
    // The clicked button can take focus back after the click finishes; assert it once more next frame.
    const frame = requestAnimationFrame(() => {
      if (document.activeElement !== el) focusAtEnd();
    });
    return () => cancelAnimationFrame(frame);
  }, [suggestionFocusToken]);

  // Autocomplete logic - memoized to prevent re-creation
  const updateAutocomplete = useCallback((text, cursorPos) => {
    // Ensure text is a string
    if (typeof text !== 'string') {
      setAutocompleteType(null);
      setAutocompleteItems([]);
      return;
    }
    
    if (text.startsWith('/')) {
      const query = text.substring(1).toLowerCase();
      const filtered = buildSlashItems(prompts, userSkills).filter(p => 
        p && p.name && (
          p.name.toLowerCase().includes(query) || 
          (p.description && p.description.toLowerCase().includes(query))
        )
      );
      setAutocompleteType('prompt');
      setAutocompleteItems(filtered);
      setAutocompleteSelectedIndex(0);
      return;
    }
    
    const beforeCursor = text.substring(0, cursorPos);
    const atIndex = beforeCursor.lastIndexOf('@');
    if (atIndex !== -1) {
      const query = beforeCursor.substring(atIndex + 1).toLowerCase();
      const filtered = (resources || []).filter(r => 
        r && r.uri && (
          r.uri.toLowerCase().includes(query) || 
          (r.description && r.description.toLowerCase().includes(query))
        )
      );
      setAutocompleteType('resource');
      setAutocompleteItems(filtered);
      setAutocompleteSelectedIndex(0);
      return;
    }
    
    setAutocompleteType(null);
    setAutocompleteItems([]);
  }, [prompts, userSkills, resources]);

  const handleInputChange = (event) => {
    const value = event.target.value;
    const cursor = event.target.selectionStart || 0;
    setInputValue(value);
    setCursorPosition(cursor);

    // Debounce autocomplete to reduce lag
    if (autocompleteDebounceRef.current) {
      clearTimeout(autocompleteDebounceRef.current);
    }

    autocompleteDebounceRef.current = setTimeout(() => {
      try {
        updateAutocomplete(value, cursor);
      } catch (error) {
        console.error('Error updating autocomplete:', error);
      }
    }, 150); // 150ms debounce
  };

  const insertAutocompleteItem = (item) => {
    if (autocompleteType === 'prompt') {
      setInputValue(`/${item.name} `);
      setCursorPosition(`/${item.name} `.length);
    } else if (autocompleteType === 'resource') {
      const beforeCursor = inputValue.substring(0, cursorPosition);
      const atIndex = beforeCursor.lastIndexOf('@');
      const beforeAt = inputValue.substring(0, atIndex);
      const afterCursor = inputValue.substring(cursorPosition);
      const newValue = `${beforeAt}@${item.uri} ${afterCursor}`;
      setInputValue(newValue);
      setCursorPosition(`${beforeAt}@${item.uri} `.length);
    }
    setAutocompleteType(null);
    setAutocompleteItems([]);
    if (inputRef.current) {
      inputRef.current.focus();
    }
  };

  /** Apply the Research toggle: "/research <text>" unless the user typed a slash command. */
  const withResearch = (text) =>
    researchMode && text && !text.startsWith('/') ? `/research ${text}` : text;

  /**
   * Single path for every outgoing user message (typed or spoken).
   * - No chat yet: create it now (start_chat is sent once the connection allows) and queue the message.
   * - Chat not ready (or socket not open): queue the message; it is flushed exactly once on chat_ready.
   * - Otherwise send immediately.
   * `draftText` / `research` are what the user typed, kept so a failed start can put it back.
   */
  const dispatchUserMessage = (messageData, userMessage, { draftText = '', research = false } = {}) => {
    let chatId = currentChatIdRef.current;
    let firstMessage = false;
    if (!chatId) {
      chatId = startChat();
      firstMessage = true;
    } else if (draftChatIdRef.current === chatId) {
      setDraft(null); // the draft now has content: it must never be deleted
      firstMessage = true;
    }
    if (firstMessage) {
      namePendingRef.current = chatId;
      setLocalChats((prev) => ({
        ...prev,
        [chatId]: { title: provisionalTitle(messageData.text), at: new Date().toISOString() },
      }));
      // The chat is not in the server list yet: show it right away. The server row replaces it.
      const firstUserId = userIdRef.current;
      if (firstUserId) {
        queryClient.setQueryData(qk.chats.active(firstUserId), (list) => addOptimisticRow(list, chatId));
      }
    }
    setComposerNotice(null);

    setChatMessages(prev => [...prev, userMessage]);

    const sock = socket.current;
    if (!chatReadyRef.current || !sock || sock.readyState !== WebSocket.OPEN) {
      messageQueueRef.current.push({ chatId, data: messageData, draftText, research, userMessage });
      return;
    }

    // Reset estimated tokens to current actual usage (starting point for new estimates)
    setEstimatedTokens(tokenUsage.total_tokens);
    sentSinceReadyRef.current = true;
    sock.send(JSON.stringify({ type: 'message', data: messageData }));
    playSound('notification');
    setIsTyping(true);
  };

  // Stop the running turn of the open chat. The server answers with a "cancelled" status (or "idle" when
  // nothing was running), which ends "working" and shows the "Stopped" marker.
  const stopTurn = () => {
    const sock = socket.current;
    const chatId = currentChatIdRef.current;
    if (!chatId || !sock || sock.readyState !== WebSocket.OPEN) return;
    stopRequestedRef.current = true;
    sock.send(JSON.stringify({ type: 'stop', chat_id: chatId, data: {} }));
  };

  const hasSendableContent =
    inputValue.trim().length > 0 || attachedFiles.some(f => f.file_id && !f.error);
  const isUploading = attachedFiles.some(f => f.uploading);
  const isConnected = connectionStatus === 'Connected';
  // Sending needs a live connection, also from the empty state: a first message with no socket
  // would otherwise sit in a chat that can never start.
  const canSend = hasSendableContent && !isUploading && isConnected;
  const sendBlockedReason =
    hasSendableContent && !isConnected ? 'Not connected. Reconnect to send your message.' : '';

  const sendMessage = () => {
    if (!canSend) {
      if (!isConnected && hasSendableContent) {
        setComposerNotice('Not connected. Your message is kept; send it once the connection is back.');
      } else if (isUploading) {
        setChatMessages(prev => [...prev, { role: 'status', text: 'Please wait for files to finish uploading.' }]);
      }
      return;
    }
    const messageToSend = inputValue.trim();
    const uploadedFiles = attachedFiles.filter(f => !f.uploading && !f.error && f.file_id);

    // Build message text - include file names if no text provided
    let finalText = messageToSend;
    if (!finalText && uploadedFiles.length > 0) {
      finalText = `[Attached ${uploadedFiles.length} file${uploadedFiles.length > 1 ? 's' : ''}: ${uploadedFiles.map(f => f.name).join(', ')}]`;
    } else {
      finalText = withResearch(finalText);
    }

    const messageData = { text: finalText };
    if (uploadedFiles.length > 0) {
      // For now, send the first file_id (backend currently supports one)
      messageData.file_id = uploadedFiles[0].file_id;
    }

    dispatchUserMessage(
      messageData,
      {
        role: 'user',
        text: finalText,
        attachments: uploadedFiles.map(f => ({
          name: f.name,
          file_id: f.file_id,
          kind: f.kind,
          kept: f.kept === true,
          description: f.description,
          size: f.size
        }))
      },
      { draftText: messageToSend, research: researchMode }
    );

    setInputValue('');
    setAutocompleteType(null);
    setAutocompleteItems([]);
    setAttachedFiles([]);  // Clear attachments after sending
  };

  // Handle speech transcript (sends directly via WebSocket, without touching the input field)
  const handleSpeechTranscript = (transcript) => {
    const text = transcript && transcript.trim();
    if (!text) {
      return;
    }
    if (!currentChatIdRef.current && !isConnected) {
      // Nothing to send it through: keep the words in the composer instead of dropping them.
      setInputValue((prev) => (prev.trim() ? `${prev}\n${text}` : text));
      setComposerNotice('Not connected. Your dictation was added to the message box.');
      return;
    }
    const finalText = withResearch(text);
    dispatchUserMessage({ text: finalText }, { role: 'user', text: finalText }, { draftText: text, research: researchMode });
  };
  // SpeechInput is memoised: hand it a stable callback that always calls the latest handler.
  const speechHandlerRef = useRef(handleSpeechTranscript);
  useEffect(() => {
    speechHandlerRef.current = handleSpeechTranscript;
  });
  const onTranscript = useCallback((transcript) => speechHandlerRef.current(transcript), []);

  // Plans: the Run button of a plan card sends /execute-plan to this chat. The document viewer's "Run in a new
  // chat" arrives as router state ({ runPlan: name }) and starts a fresh chat with the same message.
  const runPlanHandlerRef = useRef(null);
  runPlanHandlerRef.current = (name) => {
    const text = `/execute-plan ${name}`;
    dispatchUserMessage({ text }, { role: 'user', text });
  };
  const runPlanInChat = useCallback((name) => runPlanHandlerRef.current(name), []);
  const planRunValue = useMemo(
    () => ({ runPlan: isConnected && !isTyping ? runPlanInChat : null }),
    [isConnected, isTyping, runPlanInChat]
  );
  const runPlanRequest = location.state && location.state.runPlan;
  const handledRunRef = useRef(null);
  useEffect(() => {
    if (!runPlanRequest || !isOnChatRoute || !isConnected || handledRunRef.current === location.key) return;
    handledRunRef.current = location.key;
    handleNewChatRef.current({ skipNavigate: true });
    runPlanHandlerRef.current(runPlanRequest);
  }, [runPlanRequest, isOnChatRoute, isConnected, location.key]);

  const handleKeyDown = (event) => {
    if (autocompleteType && autocompleteItems.length > 0) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        setAutocompleteSelectedIndex(prev => 
          prev < autocompleteItems.length - 1 ? prev + 1 : 0
        );
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        setAutocompleteSelectedIndex(prev => 
          prev > 0 ? prev - 1 : autocompleteItems.length - 1
        );
        return;
      }
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        insertAutocompleteItem(autocompleteItems[autocompleteSelectedIndex]);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        setAutocompleteType(null);
        setAutocompleteItems([]);
        return;
      }
    }

    if (event.key === 'Enter' && !event.shiftKey && !(event.nativeEvent && event.nativeEvent.isComposing)) {
      event.preventDefault();
      sendMessage();
      return;
    }

    if (event.key === 's' && event.ctrlKey) {
      event.preventDefault();
      sendMessage();
      return;
    }

    if (event.key === 'h' && event.ctrlKey) {
      event.preventDefault();
      setShowHelpModal(true);
      return;
    }

    if (event.key === 'A' && event.ctrlKey && event.shiftKey) {
      event.preventDefault();
      if (hasAnyPermission(user)) navigate('/admin');
      return;
    }
  };

  // Check if we're on the home page
  const isHomePage = location.pathname === '/';

  const currentChat = userChats.find((c) => c.chat_id === currentChatId) || null;
  const archivedCurrent = archivedChats.find((c) => c.chat_id === currentChatId) || null;
  const titleChat = currentChat || archivedCurrent;
  // While the server-side name is still "New Chat" show a local title from the first message (display only).
  const displayChatName = (chat) =>
    chat.chat_name === DEFAULT_CHAT_NAME
      ? (localChats[chat.chat_id] && localChats[chat.chat_id].title) || 'New chat'
      : chat.chat_name;
  // A chat that exists only because a file was attached has nothing to rename, archive or delete yet.
  const isDraftChat = Boolean(currentChatId) && currentChatId === draftChatId;
  const headerTitle = currentChatId && !isDraftChat
    ? titleChat
      ? displayChatName(titleChat)
      : displayChatName({ chat_id: currentChatId, chat_name: localChatName || DEFAULT_CHAT_NAME })
    : '';
  const isAdmin = hasAnyPermission(user);

  // Empty state: no messages and nothing loading. A chat that exists only because a file was attached
  // (draft) still counts as empty.
  const isEmptyChat =
    chatMessages.length === 0 &&
    !isLoadingChat &&
    (!currentChatId || chatReady || currentChatId === draftChatId);
  const showRail = !isOnTasksRoute && !isOnBrainRoute && !isOnDocumentsRoute && !isEmptyChat;
  const railOpen = isMobile ? mobileRailOpen : desktopRailOpen;
  // Sub-agent steps folded into their `task` entries, computed once per transcript change and shared by
  // the message list and the rail.
  const nestedRef = useRef([]);
  const nestedMessages = useMemo(() => nestSubAgents(chatMessages, nestedRef.current), [chatMessages]);
  useEffect(() => {
    nestedRef.current = nestedMessages;
  }, [nestedMessages]);
  const derivedRail = useMemo(
    () => deriveRail(chatMessages, { active: isTyping, nested: nestedMessages }),
    [chatMessages, isTyping, nestedMessages]
  );
  // The plan this chat is running, if any; read again whenever a note_plan_step / write_todos result arrives or the turn changes.
  const chatPlan = useChatPlan(
    isOnChatRoute ? currentChatId : null,
    `${derivedRail.planSignature}|${(derivedRail.progress || []).map((t) => t.status[0]).join('')}|${isTyping ? 1 : 0}`
  );
  const rail = useMemo(() => ({ ...derivedRail, plan: chatPlan }), [derivedRail, chatPlan]);
  const revealInChat = (id) => {
    setRevealRequest((prev) => ({ id, nonce: (prev ? prev.nonce : 0) + 1 }));
    if (isMobile) setMobileRailOpen(false);
  };
  const showLoader =
    isLoadingChat || (Boolean(currentChatId) && !chatReady && chatMessages.length === 0);

  // Empty state: an explicit pick, else the sticky model if the server still offers it.
  const stickyModel =
    preferredModel && availableModels.some((m) => m.id === preferredModel) ? preferredModel : null;
  const activeModel = currentChatId ? currentModel : draftModel || stickyModel || defaultModel;
  const modelOptions = availableModels.length
    ? availableModels
    : activeModel
      ? [{ id: activeModel, display_name: activeModel }]
      : [];
  const modelDisabled =
    modelUpdating || (Boolean(currentChatId) && !chatReady && !startPending);

  const openSidebar = () => (isMobile ? setMobileLeftDrawerOpen(true) : setLeftSidebarOpen(true));
  const closeChatMenu = () => setChatMenu({ anchor: null, chatId: null });
  const menuChatArchived = archivedChats.some((c) => c.chat_id === chatMenu.chatId);
  const menuChat = userChats.find((c) => c.chat_id === chatMenu.chatId) || archivedChats.find((c) => c.chat_id === chatMenu.chatId);

  const handleSuggestion = (suggestion) => {
    if (suggestion.id === 'task') {
      navigate('/tasks?new=1');
      return;
    }
    if (suggestion.id === 'research') {
      setResearchMode(true);
    } else {
      setInputValue(suggestion.text);
      setCursorPosition(suggestion.text.length);
    }
    // Focus after React has committed the new text / toggle, so the caret lands at the end of it.
    setSuggestionFocusToken((t) => t + 1);
  };

  // Opens a chat from anywhere. On /tasks the chat may already be the loaded one, which handleSwitchChat
  // ignores, so the URL is changed here.
  const openChat = (chatId) => {
    if ((isOnTasksRoute || isOnBrainRoute || isOnDocumentsRoute) && chatId === currentChatId) navigate(`/chat/${chatId}`);
    else handleSwitchChat(chatId);
    if (isMobile) setMobileLeftDrawerOpen(false);
  };
  const tasksIndicator = useTasksIndicator({ onTasksPage: isOnTasksRoute });
  const unseenRunIds = useUnseenRunIds({ onTasksPage: isOnTasksRoute });

  const sidebar = (
    <Sidebar
      chats={userChats}
      archivedChats={archivedChats}
      currentChatId={isOnTasksRoute || isOnBrainRoute || isOnDocumentsRoute ? null : currentChatId}
      hiddenChatId={draftChatId}
      getChatTitle={displayChatName}
      busy={isLoadingChat}
      renamingChatId={renamingChatId}
      renameValue={renameValue}
      renameFocusToken={renameFocusToken}
      onRenameChange={setRenameValue}
      onRenameSave={(chatId) => handleRenameChat(chatId, renameValue)}
      onRenameCancel={() => {
        setRenamingChatId(null);
        setRenameValue('');
      }}
      showArchived={showArchivedChats}
      onToggleArchived={() => {
        setShowArchivedChats(!showArchivedChats);
      }}
      onSelectChat={openChat}
      onNewChat={() => handleNewChat()}
      onOpenTasks={() => {
        navigate('/tasks');
        if (isMobile) setMobileLeftDrawerOpen(false);
      }}
      tasksActive={isOnTasksRoute}
      onOpenBrain={() => {
        navigate('/brain');
        if (isMobile) setMobileLeftDrawerOpen(false);
      }}
      brainActive={isOnBrainRoute}
      onOpenDocuments={() => {
        navigate('/documents');
        if (isMobile) setMobileLeftDrawerOpen(false);
      }}
      documentsActive={isOnDocumentsRoute}
      tasksIndicator={tasksIndicator}
      unseenRunIds={unseenRunIds}
      onGoHome={() => handleNewChat()}
      onCollapse={isMobile ? () => setMobileLeftDrawerOpen(false) : () => setLeftSidebarOpen(false)}
      onOpenChatMenu={(anchor, chatId) => setChatMenu({ anchor, chatId })}
      user={user}
      isAdmin={isAdmin}
      onOpenSettings={() => setShowSettingsModal(true)}
      onOpenAccount={() => setShowUserModal(true)}
      onOpenHelp={() => setShowHelpModal(true)}
      onOpenAdmin={() => navigate('/admin')}
    />
  );

  return (
    <React.Fragment>
      {isHomePage ? (
        <Home />
      ) : (
        <Box
          sx={{
            display: 'flex',
            height: '100vh',
            '@supports (height: 100dvh)': { height: '100dvh' },
            overflow: 'hidden',
            bgcolor: 'background.default',
            color: 'text.primary',
          }}
        >
          {/* Splash Screen - shown while tools are loading */}
          {!toolsReady && <SplashScreen toolsLoading={toolsLoading} totalTools={totalTools} />}

          {/* Sidebar: temporary drawer on mobile, collapsible column on desktop */}
          {isMobile ? (
            <Drawer
              variant="temporary"
              open={mobileLeftDrawerOpen}
              onClose={() => setMobileLeftDrawerOpen(false)}
              ModalProps={{ keepMounted: true }}
              sx={{ '& .MuiDrawer-paper': { width: SIDEBAR_WIDTH, maxWidth: '85vw', boxSizing: 'border-box' } }}
            >
              {sidebar}
            </Drawer>
          ) : (
            <Box
              component="aside"
              sx={{
                width: leftSidebarOpen ? SIDEBAR_WIDTH : 0,
                flexShrink: 0,
                overflow: 'hidden',
                visibility: leftSidebarOpen ? 'visible' : 'hidden',
                borderRight: leftSidebarOpen ? '1px solid' : 'none',
                borderColor: 'border.default',
                bgcolor: 'surface.sidebar',
                boxSizing: 'content-box',
                transition: leftSidebarOpen
                  ? 'width 0.2s ease'
                  : 'width 0.2s ease, visibility 0s linear 0.2s',
                '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
              }}
            >
              <Box sx={{ width: SIDEBAR_WIDTH, height: '100%' }}>{sidebar}</Box>
            </Box>
          )}

          {/* Chat details: a drawer on mobile (on desktop the rail sits inside the main column) */}
          {isMobile && showRail && (
            <Drawer
              variant="temporary"
              anchor="right"
              open={mobileRailOpen}
              onClose={() => setMobileRailOpen(false)}
              ModalProps={{ keepMounted: true }}
              sx={{ '& .MuiDrawer-paper': { width: RAIL_WIDTH + 20, maxWidth: '90vw', boxSizing: 'border-box', bgcolor: 'surface.sidebar' } }}
            >
              <Box id="chat-rail" sx={{ height: '100%' }}>
                <ChatRail rail={rail} onReveal={revealInChat} onClose={() => setMobileRailOpen(false)} />
              </Box>
            </Drawer>
          )}

          {/* Main column */}
          <Box component="main" sx={{ flex: 1, minWidth: 0, height: '100%', display: 'flex', flexDirection: 'column' }}>
            <ChatHeader
              title={isOnTasksRoute ? 'Scheduled tasks' : isOnBrainRoute ? 'Brain' : isOnDocumentsRoute ? 'Documents' : headerTitle}
              showSidebarToggle={isMobile || !leftSidebarOpen}
              hasUnread={unreadChatCount(userChats, isOnChatRoute ? currentChatId : null) > 0}
              onToggleSidebar={openSidebar}
              onOpenTitleMenu={
                !isOnTasksRoute && !isOnBrainRoute && !isOnDocumentsRoute && titleChat && !isDraftChat ? (e) => setChatMenu({ anchor: e.currentTarget, chatId: currentChatId }) : null
              }
              onOpenHelp={() => setShowHelpModal(true)}
              tokenUsage={tokenUsage}
              estimatedTokens={estimatedTokens}
              maxTokens={MAX_TOKENS}
              showContext={isOnChatRoute}
              isSmallMobile={isSmallMobile}
              learningEnabled={isOnTasksRoute || isOnBrainRoute || isOnDocumentsRoute || isLearningEnabled(titleChat)}
              speaker={isOnTasksRoute || isOnBrainRoute || isOnDocumentsRoute ? '' : chatSpeaker(titleChat)}
              rail={
                showRail
                  ? { open: railOpen, onToggle: isMobile ? () => setMobileRailOpen((v) => !v) : toggleDesktopRail, controls: 'chat-rail' }
                  : null
              }
            />

            <Box sx={{ flex: 1, minHeight: 0, display: 'flex' }}>
            <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            {isOnTasksRoute ? (
              <Tasks onOpenChat={openChat} />
            ) : isOnBrainRoute ? (
              <React.Suspense fallback={<Box role="status" aria-label="Loading the brain" sx={{ flex: 1 }} />}>
                <Brain socketUp={isConnected} />
              </React.Suspense>
            ) : isOnDocumentsRoute ? (
              /^\/documents\/[^/]+/.test(location.pathname) ? <DocumentViewer /> : <Documents />
            ) : (
              <React.Fragment>
            {!isEmptyChat && (
              <Box sx={{ position: 'relative', flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <PlanRunContext.Provider value={planRunValue}>
                  <MessageList messages={chatMessages} nested={nestedMessages} isTyping={isTyping} scrollRef={chatScrollRef} loading={isLoadingChat} onApprovalDecision={handleApprovalDecision} revealRequest={revealRequest} />
                </PlanRunContext.Provider>
                {showLoader && (
                  <Box
                    role="status"
                    sx={{
                      position: 'absolute',
                      inset: 0,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: 1.5,
                      bgcolor: (t) => alpha(t.palette.background.default, 0.92),
                      zIndex: 2,
                    }}
                  >
                    <CircularProgress size={24} thickness={4} />
                    <Box sx={{ fontSize: 14, color: 'text.muted' }}>
                      {isLoadingChat ? 'Loading chat…' : 'Connecting to chat…'}
                    </Box>
                  </Box>
                )}
              </Box>
            )}

            {/* The composer stays mounted; in the empty state it is centred under the heading. */}
            <Box
              sx={
                isEmptyChat
                  ? { flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', justifyContent: 'center', pb: { xs: 4, sm: 10 } }
                  : { flexShrink: 0 }
              }
            >
              {isEmptyChat && (
                <Box sx={{ width: '100%', maxWidth: 740, mx: 'auto', px: { xs: 2, sm: 3 } }}>
                  <EmptyHeading />
                </Box>
              )}
              <Composer
                value={inputValue}
                onChange={handleInputChange}
                onKeyDown={handleKeyDown}
                inputRef={inputRef}
                placeholder={isEmptyChat ? 'Ask Sparky anything' : 'Ask a follow-up'}
                isSmallMobile={isSmallMobile}
                attachedFiles={attachedFiles}
                onRemoveAttachment={removeAttachment}
                onFilesSelected={handleFileChange}
                isDragging={isDragging}
                onDrop={handleDrop}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                researchMode={researchMode}
                onToggleResearch={() => setResearchMode((v) => !v)}
                models={modelOptions}
                modelValue={activeModel}
                onModelChange={handleModelSelect}
                modelDisabled={modelDisabled}
                onTranscript={onTranscript}
                speechDisabled={connectionStatus !== 'Connected'}
                speechLanguage={settings.speechLanguage}
                pauseWhileAssistantSpeaks={isAssistantSpeaking}
                onSend={sendMessage}
                canSend={canSend}
                isWorking={isTyping && Boolean(currentChatId) && chatReady}
                onStop={stopTurn}
                connectionStatus={connectionStatus}
                reconnectionError={reconnectionError}
                sendBlockedReason={sendBlockedReason}
                notice={composerNotice}
                onDismissNotice={() => setComposerNotice(null)}
                autocomplete={
                  autocompleteType
                    ? {
                        type: autocompleteType,
                        items: autocompleteItems,
                        selectedIndex: autocompleteSelectedIndex,
                        onSelect: insertAutocompleteItem,
                      }
                    : null
                }
              />
              {isEmptyChat && (
                <Box sx={{ width: '100%', maxWidth: 740, mx: 'auto', px: { xs: 2, sm: 3 } }}>
                  <Suggestions onPick={handleSuggestion} />
                </Box>
              )}
            </Box>
              </React.Fragment>
            )}
            </Box>
            {showRail && !isMobile && (
              <Box
                id="chat-rail"
                sx={{
                  width: railOpen ? RAIL_WIDTH : 0,
                  flexShrink: 0,
                  overflow: 'hidden',
                  visibility: railOpen ? 'visible' : 'hidden',
                  borderLeft: railOpen ? '1px solid' : 'none',
                  borderColor: 'border.default',
                  bgcolor: 'surface.sidebar',
                  boxSizing: 'content-box',
                  transition: railOpen ? 'width 0.2s ease' : 'width 0.2s ease, visibility 0s linear 0.2s',
                  '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
                }}
              >
                <Box sx={{ width: RAIL_WIDTH, height: '100%' }}>
                  <ChatRail rail={rail} onReveal={revealInChat} />
                </Box>
              </Box>
            )}
            </Box>
          </Box>

          {/* Speech Output - Only render when TTS is enabled to prevent loading VITS module */}
          {settings.speechEnabled && (
            <SpeechOutput
              enabled={settings.speechEnabled}
              textToSpeak={lastBotMessage}
              language={settings.speechLanguage}
              onSpeechEnd={() => {
                setLastBotMessage('');
                setIsAssistantSpeaking(false);
              }}
              onSpeechStart={() => setIsAssistantSpeaking(true)}
              showControls={false}
            />
          )}

          {/* Toasts share one column (top-right, stacked): finished scheduled runs and new messages in other chats.
              ChatUnreadManager also marks the open chat read and puts the unread count in the tab title. */}
          <ToastStack>
            <RunToast onOpenChat={openChat} />
            <ChatUnreadManager
              openChatId={isOnChatRoute ? currentChatId : null}
              onOpenChat={openChat}
              getChatTitle={displayChatName}
            />
          </ToastStack>

          {/* Chat actions menu (sidebar rows and header title) */}
          <ChatActionsMenu
            anchorEl={chatMenu.anchor}
            archived={menuChatArchived}
            learningEnabled={isLearningEnabled(menuChat)}
            onToggleLearning={() => {
              setChatLearningMutation.mutate({ chatId: chatMenu.chatId, enabled: !isLearningEnabled(menuChat) });
              closeChatMenu();
            }}
            onSetSpeaker={() => {
              setSpeakerDialogChatId(chatMenu.chatId);
              closeChatMenu();
            }}
            onMarkUnread={() => {
              suppressToastFor(chatMenu.chatId);
              holdUnread(chatMenu.chatId);
              markChatUnreadMutation.mutate({ chatId: chatMenu.chatId });
              closeChatMenu();
            }}
            onClose={closeChatMenu}
            onExited={() => {
              // The menu hands focus back to its trigger while it closes; the rename field takes it only
              // after that, so typing goes straight into the field.
              if (renameFocusPendingRef.current) {
                renameFocusPendingRef.current = false;
                setRenameFocusToken((t) => t + 1);
              }
            }}
            onRename={() => {
              const chat = userChats.find((c) => c.chat_id === chatMenu.chatId);
              if (chat) {
                setRenamingChatId(chat.chat_id);
                setRenameValue(chat.chat_name);
                renameFocusPendingRef.current = true;
                openSidebar(); // desktop: expand the sidebar; mobile: open the drawer
              }
              closeChatMenu();
            }}
            onArchive={() => {
              handleArchiveChat(chatMenu.chatId);
              closeChatMenu();
            }}
            onUnarchive={() => {
              handleUnarchiveChat(chatMenu.chatId);
              closeChatMenu();
            }}
            onDelete={() => {
              setDeleteTarget(chatMenu.chatId);
              closeChatMenu();
            }}
          />

          <SpeakerDialog
            open={Boolean(speakerDialogChatId)}
            speaker={chatSpeaker(userChats.find((c) => c.chat_id === speakerDialogChatId))}
            onSave={(name) => {
              setChatSpeakerMutation.mutate({ chatId: speakerDialogChatId, speaker: name });
              setSpeakerDialogChatId(null);
            }}
            onClear={() => {
              setChatSpeakerMutation.mutate({ chatId: speakerDialogChatId, speaker: null });
              setSpeakerDialogChatId(null);
            }}
            onClose={() => setSpeakerDialogChatId(null)}
          />

          <ConfirmDialog
            open={Boolean(deleteTarget)}
            title="Delete this chat?"
            message="The conversation and its saved state will be removed. This can't be undone."
            confirmLabel="Delete"
            destructive
            busy={deleting}
            onConfirm={confirmDeleteChat}
            onClose={() => setDeleteTarget(null)}
          />

          {/* Modals */}
          <HelpModal
            isOpen={showHelpModal}
            onClose={() => setShowHelpModal(false)}
            resources={resources}
            prompts={prompts}
            toolUses={toolUses}
            toolResults={toolResults}
          />

          <UserModal
            isOpen={showUserModal}
            onClose={() => setShowUserModal(false)}
          />

          <SettingsModal
            isOpen={showSettingsModal}
            onClose={() => setShowSettingsModal(false)}
            onAppearanceChange={onAppearanceChange}
          />
        </Box>
      )}
    </React.Fragment>
  );
}

export default App;
