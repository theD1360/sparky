import React, { useState, useEffect, useRef, useCallback, startTransition } from 'react';
import { useNavigate, useParams, useLocation } from 'react-router-dom';
import ReconnectingWebSocket from 'reconnecting-websocket';
import { apiUrl, getChatWsUrl } from './config';
import { Box, CircularProgress, Drawer, useMediaQuery, useTheme } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { Composer, ChatHeader, MessageList, EmptyHeading, Suggestions } from './components/chat';
import { buildMessagesFromHistory } from './components/chat/chatHistory';
import SpeechOutput from './components/chat/SpeechOutput';
import { Sidebar, ChatActionsMenu } from './components/layout';
import { HelpModal, UserModal, SettingsModal } from './components/modals';
import { SplashScreen, ConfirmDialog } from './components/common';
import Home from './pages/Home';
import { useSettings } from './hooks';
import { useAuth } from './components/auth/AuthProvider';
import { stripMarkdown } from './utils/textUtils';
import { fetchModels, updateChatModel, deleteChat } from './services/api';
import { DEFAULT_CHAT_NAME, provisionalTitle } from './components/chat/chatTitle';
import { createChatReadiness } from './utils/chatReadiness';
import { readDraft, writeDraft, clearDraft, isStale, DRAFT_HEARTBEAT_MS } from './utils/draftStorage';
import { readPreferredModel, writePreferredModel } from './utils/preferredModel';

const SIDEBAR_WIDTH = 268;
const MAX_TOKENS = 1000000; // 1M token context window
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

  // Responsive design
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md')); // md = 900px
  const isSmallMobile = useMediaQuery(theme.breakpoints.down('sm')); // sm = 600px
  const [mobileLeftDrawerOpen, setMobileLeftDrawerOpen] = useState(false);
  const [leftSidebarOpen, setLeftSidebarOpen] = useState(true); // Desktop sidebar state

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
  const [userChats, setUserChats] = useState([]);
  const [archivedChats, setArchivedChats] = useState([]);
  const [showArchivedChats, setShowArchivedChats] = useState(false);
  const [currentModel, setCurrentModel] = useState('');
  const [draftModel, setDraftModel] = useState(null); // model picked before the chat exists
  const [availableModels, setAvailableModels] = useState([]);
  // Filled from GET /api/models; no hard-coded provider default.
  const [defaultModel, setDefaultModel] = useState('');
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
  const listRefreshTimersRef = useRef([]);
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
      if (namePendingRef.current === pending.chatId) namePendingRef.current = null;
      const first = queued[0];
      return { chatId: pending.chatId, text: first ? first.draftText : '', research: first ? first.research : false, model };
    },
    [clearStartTimer]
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

      const formData = new FormData();
      formData.append('file', file);
      // The server takes the uploader from the token, not from the URL.
      const uploadResponse = await fetch(
        apiUrl(`/upload_file?chat_id=${encodeURIComponent(chatId)}`),
        {
          method: 'POST',
          headers: getAuthHeaders(),
          body: formData,
        }
      );

      if (!uploadResponse.ok) {
        const error = await uploadResponse.json();
        console.error('File upload failed:', error);
        fail(error.error || error.detail || 'Upload failed');
        return;
      }

      const uploadResult = await uploadResponse.json();
      setAttachedFiles(prev => prev.map(f =>
        f.id === fileId ? {
          ...f,
          uploading: false,
          file_id: uploadResult.file_id,
          description: uploadResult.description
        } : f
      ));
    } catch (error) {
      console.error('Error uploading file:', error);
      fail(error.message);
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

  const fetchUserChats = useCallback(async (userId) => {
    try {
      // Get auth token from localStorage
      const token = localStorage.getItem('access_token');
      const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
      
      const response = await fetch(apiUrl(`/api/user/${userId}/chats?include_archived=false`), {
        headers
      });
      const data = await response.json();
      // Filter out any archived chats on client side as extra safety
      const activeChats = (data.chats || []).filter(chat => !chat.archived);
      setUserChats(activeChats);
    } catch (error) {
      console.error("Error fetching user chats:", error);
    }
  }, []);

  const fetchArchivedChats = useCallback(async (userId) => {
    try {
      // Get auth token from localStorage
      const token = localStorage.getItem('access_token');
      const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
      
      const response = await fetch(apiUrl(`/api/user/${userId}/chats?include_archived=true`), {
        headers
      });
      const data = await response.json();
      // Filter to only get archived chats
      const archived = (data.chats || []).filter(chat => chat.archived);
      setArchivedChats(archived);
    } catch (error) {
      console.error("Error fetching archived chats:", error);
    }
  }, []);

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
          setChatMessages(buildMessagesFromHistory(data.messages));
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
      await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}`), {
        method: 'PUT',
        headers: { 
          'Content-Type': 'application/json',
          ...getAuthHeaders(),
        },
        body: JSON.stringify({ chat_name: newName })
      });
      
      // Update local state
      setUserChats(prevChats => 
        prevChats.map(chat => 
          chat.chat_id === chatId ? { ...chat, chat_name: newName } : chat
        )
      );
      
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
    const userId = getUserId();

    try {
      const response = await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}`), {
        method: 'DELETE',
        headers: getAuthHeaders()
      });

      if (response.ok) {
        forgetLocalChat(chatId);
        // Refresh both lists from server
        await fetchUserChats(userId);
        if (showArchivedChats) {
          await fetchArchivedChats(userId);
        }

        // If we deleted the current chat, go back to the empty new-chat state (nothing is created)
        if (currentChatId === chatId) {
          handleNewChat();
        }
      } else {
        console.error('Failed to delete chat');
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
    const userId = getUserId();
    
    try {
      const response = await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}/archive`), {
        method: 'POST',
        headers: getAuthHeaders()
      });
      
      if (response.ok) {
        forgetLocalChat(chatId);
        // Refresh both lists from server to ensure consistency
        await fetchUserChats(userId);
        if (showArchivedChats) {
          await fetchArchivedChats(userId);
        }
        
        // If we archived the current chat, go back to the empty new-chat state
        if (currentChatId === chatId) {
          handleNewChat();
        }
        
      } else {
        console.error('Failed to archive chat');
      }
    } catch (error) {
      console.error('Error archiving chat:', error);
    }
  };

  const handleUnarchiveChat = async (chatId) => {
    const userId = getUserId();
    
    try {
      const response = await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}/unarchive`), {
        method: 'POST',
        headers: getAuthHeaders()
      });
      
      if (response.ok) {
        // Refresh both lists from server to ensure consistency
        await fetchUserChats(userId);
        await fetchArchivedChats(userId);
        
      } else {
        console.error('Failed to unarchive chat');
      }
    } catch (error) {
      console.error('Error unarchiving chat:', error);
    }
  };

  // True while on any /chat route — used so chat-id URL changes do not reconnect WS.
  const isOnChatRoute = location.pathname.startsWith('/chat');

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
      listRefreshTimersRef.current.forEach(clearTimeout);
      listRefreshTimersRef.current = [];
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
    // Only connect if we're on the chat route. Depend on isOnChatRoute (boolean),
    // not the full pathname — otherwise every new/switched chat_id reconnects WS,
    // races start_chat with switch_chat, and surfaces "memory not set".
    if (!isOnChatRoute) {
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
          setChatReadyState(true); // Mark chat as ready - messages can now be sent
          setIsLoadingChat(false); // Clear loading state
          if (data.data.model) {
            setCurrentModel(data.data.model);
            setUserChats((prev) =>
              prev.map((chat) =>
                chat.chat_id === readyChatId
                  ? { ...chat, model: data.data.model }
                  : chat
              )
            );
          }

          // Refresh chat list to show the new/updated chat
          const userId = getUserId();
          setTimeout(() => fetchUserChats(userId), 1000);

          // Apply the model picked before the chat existed, then flush queued messages.
          // The queue is a ref and entries are removed before sending, so a duplicate chat_ready
          // (start_chat + switch_chat race) can never send a message twice.
          (async () => {
            const pm = pendingModelRef.current;
            if (pm && pm.chatId === readyChatId) {
              if (!pm.promise) {
                pm.promise = (async () => {
                  try {
                    await updateChatModel(getUserId(), readyChatId, pm.model);
                    setCurrentModel(pm.model);
                    setUserChats((prev) =>
                      prev.map((chat) => (chat.chat_id === readyChatId ? { ...chat, model: pm.model } : chat))
                    );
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
            queued.forEach((queuedMsg) => {
              socket.current.send(JSON.stringify({ type: 'message', data: queuedMsg.data }));
            });
            setIsTyping(true);
          })();
          break;
        }

        case 'message':
          setIsTyping(false); // Stop typing on actual message
          {
            const replyText = (data.data && data.data.text) || '';
            // The server titles a new chat after the first reply, asynchronously: refresh the list
            // shortly after, and once more in case the rename lands later.
            if (namePendingRef.current && namePendingRef.current === currentChatIdRef.current) {
              namePendingRef.current = null;
              const refreshUserId = getUserId();
              listRefreshTimersRef.current.push(
                setTimeout(() => fetchUserChats(refreshUserId), 800),
                setTimeout(() => fetchUserChats(refreshUserId), 5800)
              );
            }
            // Empty model replies still clear thinking; show a visible placeholder.
            setChatMessages(prev => [...prev, {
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
          const toolUseText = `${data.data.name}(${JSON.stringify(data.data.args)})`;
          setChatMessages(prev => [...prev, { 
            role: 'tool_use', 
            text: toolUseText, 
            toolData: data.data,
            timestamp: Date.now() // Add timestamp for pairing
          }]);
          setToolUses(prev => [...prev, data.data]);
          break;
          
        case 'tool_result':
          // Pair with matching tool_use message
          const toolResultText = `${data.data.result}`;
          setChatMessages(prev => {
            const newMessages = [...prev];
            // Find the most recent matching tool_use message
            let toolUseIndex = -1;
            for (let i = newMessages.length - 1; i >= 0; i--) {
              if (newMessages[i].role === 'tool_use' && 
                  newMessages[i].toolData?.name === data.data.name) {
                toolUseIndex = i;
                break;
              }
            }
            
            if (toolUseIndex >= 0 && newMessages[toolUseIndex]) {
              // Replace tool_use with unified tool message
              const toolUseMsg = newMessages[toolUseIndex];
              if (toolUseMsg && toolUseMsg.role === 'tool_use') {
                newMessages[toolUseIndex] = {
                  role: 'tool',
                  toolName: data.data.name,
                  args: (toolUseMsg.toolData && toolUseMsg.toolData.args) || toolUseMsg.args || {},
                  result: toolResultText,
                  status: data.data.status || 'success',
                  toolData: {
                    use: toolUseMsg.toolData || { name: data.data.name, args: toolUseMsg.args },
                    result: {
                      ...data.data,
                      result_content: data.data.result_content,
                      content_type: data.data.content_type,
                      messages: data.data.messages
                    }
                  }
                };
                // Don't add separate tool_result message
                return newMessages;
              }
            }
            // No matching tool_use found, add as separate tool_result
            newMessages.push({ 
              role: 'tool_result', 
              text: toolResultText, 
              toolData: data.data 
            });
            return newMessages;
          });
          setToolResults(prev => [...prev, data.data]);
          break;
          
        case 'thought':
          setChatMessages(prev => [...prev, { role: 'thought', text: data.data.text }]);
          break;
          
        case 'status':
          setIsTyping(false); // Stop typing on status
          setChatMessages(prev => [...prev, { role: 'status', text: data.data.message }]);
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
        
        case 'token_usage':
          // Update token usage display
          setTokenUsage({
            input_tokens: data.data.input_tokens || 0,
            output_tokens: data.data.output_tokens || 0,
            total_tokens: data.data.total_tokens || 0,
            cached_tokens: data.data.cached_tokens
          });
          break;
        
        case 'token_estimate':
          // Accumulate estimated tokens
          const { estimated_tokens, source } = data.data;
          
          if (source === 'history') {
            // For history, set the baseline estimate
            setEstimatedTokens(estimated_tokens);
          } else {
            // For incremental estimates (message, thought, tool_call, etc.), accumulate
            setEstimatedTokens(prev => prev + estimated_tokens);
          }
          break;
          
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
  }, [isOnChatRoute, token, refreshAccessToken, logout]); // eslint-disable-line react-hooks/exhaustive-deps -- Reconnect on chat-route enter/leave or auth change

  // Fetch chats on mount
  useEffect(() => {
    const userId = getUserId();
    fetchUserChats(userId);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Load available LLM models for the chat header picker
  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    (async () => {
      try {
        const data = await fetchModels();
        if (cancelled) return;
        setAvailableModels(data.models || []);
        if (data.default) {
          setDefaultModel(data.default);
          // Keep the current selection only if the server still offers it.
          const ids = (data.models || []).map((m) => m.id);
          setCurrentModel((prev) => (prev && ids.includes(prev) ? prev : data.default));
        }
      } catch (error) {
        console.error('Error fetching models:', error);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token]);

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
      const userId = getUserId();
      await updateChatModel(userId, chatId, nextModel);
      rememberModel(nextModel);
      setUserChats((prev) =>
        prev.map((chat) =>
          chat.chat_id === chatId ? { ...chat, model: nextModel } : chat
        )
      );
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
      const filtered = (prompts || []).filter(p => 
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
  }, [prompts, resources]);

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
    sock.send(JSON.stringify({ type: 'message', data: messageData }));
    playSound('notification');
    setIsTyping(true);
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
      navigate('/admin');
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
  // A chat whose first message was just sent is not in the server list yet: show it right away.
  const sidebarChats = (() => {
    const known = new Set([...userChats, ...archivedChats].map((c) => c.chat_id));
    const optimistic = Object.entries(localChats)
      .filter(([id]) => !known.has(id) && id !== draftChatId)
      .map(([id, local]) => ({
        chat_id: id,
        chat_name: DEFAULT_CHAT_NAME,
        updated_at: local.at,
        optimistic: true,
      }));
    return optimistic.length ? [...optimistic, ...userChats] : userChats;
  })();
  const isAdmin = Boolean(user && user.roles && user.roles.includes('admin'));

  // Empty state: no messages and nothing loading. A chat that exists only because a file was attached
  // (draft) still counts as empty.
  const isEmptyChat =
    chatMessages.length === 0 &&
    !isLoadingChat &&
    (!currentChatId || chatReady || currentChatId === draftChatId);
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

  const handleSuggestion = (suggestion) => {
    if (suggestion.id === 'research') {
      setResearchMode(true);
    } else {
      setInputValue(suggestion.text);
      setCursorPosition(suggestion.text.length);
    }
    // Focus after React has committed the new text / toggle, so the caret lands at the end of it.
    setSuggestionFocusToken((t) => t + 1);
  };

  const sidebar = (
    <Sidebar
      chats={sidebarChats}
      archivedChats={archivedChats}
      currentChatId={currentChatId}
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
        if (!showArchivedChats) {
          fetchArchivedChats(getUserId());
        }
      }}
      onSelectChat={handleSwitchChat}
      onNewChat={() => handleNewChat()}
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

          {/* Main column */}
          <Box component="main" sx={{ flex: 1, minWidth: 0, height: '100%', display: 'flex', flexDirection: 'column' }}>
            <ChatHeader
              title={headerTitle}
              showSidebarToggle={isMobile || !leftSidebarOpen}
              onToggleSidebar={openSidebar}
              onOpenTitleMenu={
                titleChat && !isDraftChat ? (e) => setChatMenu({ anchor: e.currentTarget, chatId: currentChatId }) : null
              }
              onOpenHelp={() => setShowHelpModal(true)}
              tokenUsage={tokenUsage}
              estimatedTokens={estimatedTokens}
              maxTokens={MAX_TOKENS}
              isSmallMobile={isSmallMobile}
            />

            {!isEmptyChat && (
              <Box sx={{ position: 'relative', flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <MessageList messages={chatMessages} isTyping={isTyping} scrollRef={chatScrollRef} loading={isLoadingChat} />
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

          {/* Chat actions menu (sidebar rows and header title) */}
          <ChatActionsMenu
            anchorEl={chatMenu.anchor}
            archived={menuChatArchived}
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
