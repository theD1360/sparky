import React, { useState, useEffect, useRef, useCallback, startTransition } from 'react';
import { Routes, Route, useNavigate, useParams, useLocation } from 'react-router-dom';
import ReconnectingWebSocket from 'reconnecting-websocket';
import { apiUrl, getChatWsUrl } from './config';
import {
  Box,
  TextField,
  IconButton,
  Drawer,
  Typography,
  Stack,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Divider,
  Avatar,
  Toolbar,
  AppBar,
  InputAdornment,
  Chip,
  CircularProgress,
  useMediaQuery,
  useTheme,
  Select,
  MenuItem,
  FormControl,
  Menu,
  Collapse,
} from '@mui/material';
import {
  Help as HelpIcon,
  Close as CloseIcon,
  Chat as ChatIcon,
  Settings as SettingsIcon,
  Person as PersonIcon,
  Send as SendIcon,
  Delete as DeleteIcon,
  Edit as EditIcon,
  AttachFile as AttachFileIcon,
  Error as ErrorIcon,
  InsertDriveFile as FileIcon,
  Menu as MenuIcon,
  MoreVert as MoreVertIcon,
  Archive as ArchiveIcon,
  Unarchive as UnarchiveIcon,
  ExpandMore as ExpandMoreIcon,
  ChevronRight as ChevronRightIcon,
} from '@mui/icons-material';
import ChatMessage from './components/chat/ChatMessage';
import AutocompleteDropdown from './components/chat/AutocompleteDropdown';
import SpeechInput from './components/chat/SpeechInput';
import SpeechOutput from './components/chat/SpeechOutput';
import { HelpModal, UserModal, SettingsModal } from './components/modals';
import SplashScreen from './components/common/SplashScreen';
import Home from './pages/Home';
import { useSettings } from './hooks';
import { useAuth } from './components/auth/AuthProvider';
import { stripMarkdown } from './utils/textUtils';
import { fetchModels, updateChatModel } from './services/api';

const SIDEBAR_WIDTH = 280;

function App({ onThemeChange }) {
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
  const [pendingMessage, setPendingMessage] = useState(null);
  
  // Tool loading state
  const [toolsLoading, setToolsLoading] = useState([]);
  const [toolsReady, setToolsReady] = useState(false);
  const [totalTools, setTotalTools] = useState(0);
  
  // Chat readiness state - prevents message loss
  const [chatReady, setChatReady] = useState(false);
  const [messageQueue, setMessageQueue] = useState([]);
  
  // Input state
  const [inputValue, setInputValue] = useState('');
  const [cursorPosition, setCursorPosition] = useState(0);
  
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
  const [currentChatId, setCurrentChatId] = useState(null);
  const [currentModel, setCurrentModel] = useState('');
  const [availableModels, setAvailableModels] = useState([]);
  // Filled from GET /api/models; no hard-coded provider default.
  const [defaultModel, setDefaultModel] = useState('');
  const [modelUpdating, setModelUpdating] = useState(false);
  const [renamingChatId, setRenamingChatId] = useState(null);
  const [renameValue, setRenameValue] = useState('');
  const [actionMenuAnchor, setActionMenuAnchor] = useState(null);
  const [actionMenuChatId, setActionMenuChatId] = useState(null);

  // UI state - Modals
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [showUserModal, setShowUserModal] = useState(false);
  const [showSettingsModal, setShowSettingsModal] = useState(false);
  const [attachedFiles, setAttachedFiles] = useState([]);
  const [isDragging, setIsDragging] = useState(false);
  
  // Token usage state
  const [tokenUsage, setTokenUsage] = useState({ input_tokens: 0, output_tokens: 0, total_tokens: 0 });
  const [estimatedTokens, setEstimatedTokens] = useState(0); // Cumulative estimated tokens
  const [maxTokens] = useState(1000000); // 1M token context window

  const uploadFile = async (file) => {
    console.log('Uploading file immediately:', file.name, 'type:', file.type, 'size:', file.size);
    
    // Add file to list with uploading status
    const fileId = `temp-${Date.now()}-${Math.random()}`;
    const fileEntry = { id: fileId, name: file.name, size: file.size, uploading: true, error: null, file_id: null };
    setAttachedFiles(prev => [...prev, fileEntry]);

    try {
      const formData = new FormData();
      formData.append('file', file);
      
      const userId = getUserId();
      if (!userId) {
        console.error('Cannot upload file: user not authenticated');
        return;
      }
      const uploadUrl = apiUrl(`/upload_file?chat_id=${currentChatId}&user_id=${userId}`);
      console.log('Upload URL:', uploadUrl);
      
      const uploadResponse = await fetch(uploadUrl, {
        method: 'POST',
        body: formData
      });
      
      console.log('Upload response status:', uploadResponse.status);
      
      if (!uploadResponse.ok) {
        const error = await uploadResponse.json();
        console.error('File upload failed:', error);
        // Update file entry with error
        setAttachedFiles(prev => prev.map(f => 
          f.id === fileId ? { ...f, uploading: false, error: error.error || error.detail || 'Upload failed' } : f
        ));
        return;
      }
      
      const uploadResult = await uploadResponse.json();
      console.log('File uploaded successfully:', uploadResult);
      
      // Update file entry with success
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
      setAttachedFiles(prev => prev.map(f => 
        f.id === fileId ? { ...f, uploading: false, error: error.message } : f
      ));
    }
  };

  const handleFileChange = (event) => {
    const files = Array.from(event.target.files);
    files.forEach(file => {
      console.log('File selected via button:', file.name, 'type:', file.type, 'size:', file.size);
      uploadFile(file);
    });
    // Clear input so same file can be selected again
    event.target.value = '';
  };

  const handleDrop = (event) => {
    event.preventDefault();
    setIsDragging(false);
    const files = Array.from(event.dataTransfer.files);
    files.forEach(file => {
      console.log('File dropped:', file.name, 'type:', file.type, 'size:', file.size);
      uploadFile(file);
    });
  };

  const handleDragOver = (event) => {
    event.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (event) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const removeAttachment = (fileId) => {
    setAttachedFiles(prev => prev.filter(f => f.id !== fileId));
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
      console.log('Fetched active chats:', activeChats.length);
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
      console.log('Fetched archived chats:', archived.length);
    } catch (error) {
      console.error("Error fetching archived chats:", error);
    }
  }, []);

  const handleNewChat = async () => {
    console.log('Creating new chat - generating chat_id');
    
    // Generate a new chat_id on the client side
    const newChatId = 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function(c) {
      const r = Math.random() * 16 | 0;
      const v = c === 'x' ? r : (r & 0x3 | 0x8);
      return v.toString(16);
    });
    
    console.log('Generated new chat_id:', newChatId);
    
    // Clear current chat state
    setChatMessages([]);
    setChatReady(false); // Mark chat as NOT ready until server confirms
    setMessageQueue([]); // Clear message queue for new chat
    setEstimatedTokens(0); // Reset estimated tokens for new chat
    
    // Set the new chat ID immediately (optimistic)
    setCurrentChatId(newChatId);
    
    // Navigate to the new chat URL immediately (optimistic)
    navigate(`/chat/${newChatId}`);
    
    // Close mobile drawer after creating new chat
    if (isMobile) {
      setMobileLeftDrawerOpen(false);
    }
    
    // Send start_chat message to server
    if (socket.current && socket.current.readyState === WebSocket.OPEN && toolsReady) {
      const startChatMessage = {
        type: 'start_chat',
        data: {
          chat_id: newChatId,
          chat_name: `Chat ${newChatId.substring(0, 8)}`
        },
      };
      console.log('Sending start_chat message:', startChatMessage);
      socket.current.send(JSON.stringify(startChatMessage));
    }
  };

  const loadChatHistory = async (chatId) => {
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
      
      if (response.ok) {
        const data = await response.json();
        console.log('Loaded chat history:', data);
        
        // Transform backend messages to UI format
        // Use startTransition to prevent blocking the UI when loading many messages
        const messageCount = data.messages.length;
        startTransition(() => {
          const loadedMessages = [];
          
          // First pass: collect all messages
          const tempMessages = [];
          data.messages.forEach(msg => {
            const message_type = msg.message_type || 'message';
            // Identity / system scaffolding should not appear in the chat transcript.
            if (msg.internal || message_type === 'internal') {
              return;
            }
            
            // Handle different message types
            if (message_type === 'tool_use') {
              // Format tool use text consistently
              const toolUseText = msg.tool_name && msg.tool_args 
                ? `${msg.tool_name}(${JSON.stringify(msg.tool_args)})`
                : msg.text;
              // Add to temp messages with special role
              tempMessages.push({
                role: 'tool_use',
                text: toolUseText,
                toolData: { name: msg.tool_name || 'unknown', args: msg.tool_args || {} },
                toolName: msg.tool_name || 'unknown',
                args: msg.tool_args || {}
              });
            } else if (message_type === 'tool_result') {
              // Add to temp messages with special role
              // Extract structured data if available (from new format)
              const resultData = typeof msg.text === 'string' ? (() => {
                try {
                  const parsed = JSON.parse(msg.text);
                  return parsed;
                } catch {
                  return null;
                }
              })() : msg.text;
              
              tempMessages.push({
                role: 'tool_result',
                text: msg.text || '',
                toolData: { 
                  result: msg.text || '', 
                  name: msg.tool_name || 'unknown', 
                  status: msg.status,
                  result_content: msg.result_content || (resultData && (resultData.result || resultData.content || resultData)),
                  messages: msg.messages || (resultData && (resultData.messages || (resultData.message ? [resultData.message] : null)))
                },
                toolName: msg.tool_name || 'unknown',
                status: msg.status,
                result_content: msg.result_content,
                messages: msg.messages
              });
            } else if (message_type === 'thought') {
              // Skip thought bubbles in history reload (noisy / often echo the user turn).
              return;
            } else {
              // Regular messages (user or model). Normalize model → bot for UI.
              const role = msg.role === 'model' ? 'bot' : msg.role;
              tempMessages.push({
                role,
                text: msg.text,
                attachments: msg.attachments || null
              });
            }
          });

          // Drop duplicate user/bot messages from dual-persist bugs (not only consecutive).
          const seen = new Set();
          const deduped = [];
          for (const msg of tempMessages) {
            const isTranscript = msg.role === 'user' || msg.role === 'bot' || msg.role === 'model';
            if (isTranscript) {
              const key = `${msg.role}|${msg.text}`;
              if (seen.has(key)) {
                continue;
              }
              seen.add(key);
            }
            deduped.push(msg);
          }
          tempMessages.length = 0;
          tempMessages.push(...deduped);
          
          // Second pass: pair tool_use and tool_result messages
          const pairedMessages = [];
          const toolUseMap = new Map(); // Map tool name to tool_use message index
          
          tempMessages.forEach((msg, index) => {
            if (msg.role === 'tool_use') {
              // Store tool_use for potential pairing
              if (msg.toolName) {
                toolUseMap.set(msg.toolName, pairedMessages.length);
              }
              pairedMessages.push(msg);
            } else if (msg.role === 'tool_result') {
              // Try to find matching tool_use
              if (msg.toolName) {
                const toolUseIndex = toolUseMap.get(msg.toolName);
                if (toolUseIndex !== undefined && toolUseIndex !== null && pairedMessages[toolUseIndex]) {
                  // Replace the tool_use message with unified tool message
                  const toolUseMsg = pairedMessages[toolUseIndex];
                  if (toolUseMsg && toolUseMsg.role === 'tool_use') {
                    pairedMessages[toolUseIndex] = {
                      role: 'tool',
                      toolName: msg.toolName || toolUseMsg.toolName,
                      args: (toolUseMsg.toolData && toolUseMsg.toolData.args) || toolUseMsg.args || {},
                      result: msg.text || '',
                      status: (msg.toolData && msg.toolData.status) || msg.status || 'success',
                      toolData: {
                        use: toolUseMsg.toolData || { name: toolUseMsg.toolName, args: toolUseMsg.args },
                        result: {
                          ...(msg.toolData || { result: msg.text, name: msg.toolName }),
                          result_content: (msg.toolData && msg.toolData.result_content) || msg.result_content,
                          content_type: (msg.toolData && msg.toolData.content_type) || msg.content_type,
                          messages: (msg.toolData && msg.toolData.messages) || msg.messages
                        }
                      }
                    };
                    toolUseMap.delete(msg.toolName); // Remove from map
                    // Don't add separate tool_result message
                    return; // Skip adding this message
                  }
                }
              }
              // No matching tool_use found, add as separate tool_result
              pairedMessages.push(msg);
            } else {
              // Regular message, add as-is
              pairedMessages.push(msg);
            }
          });
          
          setChatMessages(pairedMessages);
          console.log(`Loaded ${loadedMessages.length} messages`);
        });
      } else {
        console.log('No history found for chat, starting fresh');
        setChatMessages([]);
      }
    } catch (error) {
      if (error.name === 'AbortError') {
        console.error('Loading chat history timed out after 10 seconds');
        setChatMessages(prev => [...prev, { 
          role: 'error', 
          text: 'Failed to load chat history (timeout). Please try again.' 
        }]);
      } else {
        console.error('Error loading chat history:', error);
      }
      setChatMessages([]);
    } finally {
      setIsLoadingChat(false);
    }
  };

  const handleSwitchChat = async (chatId) => {
    // Don't switch if already on this chat
    if (currentChatId === chatId) {
      console.log('Already on this chat');
      return;
    }
    
    console.log('Switching to chat:', chatId);
    setCurrentChatId(chatId);
    setChatReady(false); // Mark chat as NOT ready until server confirms
    setMessageQueue([]); // Clear message queue when switching chats
    setEstimatedTokens(0); // Reset estimated tokens (will be set by history estimate)
    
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
      const switchChatMessage = {
        type: 'switch_chat',
        data: {
          chat_id: chatId
        },
      };
      console.log('Sending switch_chat message:', switchChatMessage);
      socket.current.send(JSON.stringify(switchChatMessage));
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

  const handleDeleteChat = async (chatId) => {
    const userId = getUserId();
    
    if (!window.confirm('Are you sure you want to delete this chat? This action cannot be undone.')) {
      return;
    }
    
    try {
      const response = await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}`), {
        method: 'DELETE',
        headers: getAuthHeaders()
      });
      
      if (response.ok) {
        // Refresh both lists from server
        await fetchUserChats(userId);
        if (showArchivedChats) {
          await fetchArchivedChats(userId);
        }
        
        // If we deleted the current chat, start a new one
        if (currentChatId === chatId) {
          handleNewChat();
        }
        
        console.log('Chat deleted successfully');
      } else {
        console.error('Failed to delete chat');
      }
    } catch (error) {
      console.error('Error deleting chat:', error);
    }
  };

  const handleArchiveChat = async (chatId) => {
    const userId = getUserId();
    
    try {
      const response = await fetch(apiUrl(`/api/user/${userId}/chats/${chatId}/archive`), {
        method: 'POST',
        headers: getAuthHeaders()
      });
      
      if (response.ok) {
        // Refresh both lists from server to ensure consistency
        await fetchUserChats(userId);
        if (showArchivedChats) {
          await fetchArchivedChats(userId);
        }
        
        // If we archived the current chat, start a new one
        if (currentChatId === chatId) {
          handleNewChat();
        }
        
        console.log('Chat archived successfully');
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
        
        console.log('Chat unarchived successfully');
      } else {
        console.error('Failed to unarchive chat');
      }
    } catch (error) {
      console.error('Error unarchiving chat:', error);
    }
  };

  const [isTyping, setIsTyping] = useState(false);
  const [autocompleteType, setAutocompleteType] = useState(null);
  const [autocompleteItems, setAutocompleteItems] = useState([]);
  const [autocompleteSelectedIndex, setAutocompleteSelectedIndex] = useState(0);
  const [autocompletePosition, setAutocompletePosition] = useState(null);
  
  // Refs
  const socket = useRef(null);
  const toolsReadyRef = useRef(false);
  const currentChatIdRef = useRef(null);
  const pendingMessageRef = useRef(null);
  const [connectionStatus, setConnectionStatus] = useState('Connecting...');
  const [reconnectionAttempts, setReconnectionAttempts] = useState(0);
  const [reconnectionError, setReconnectionError] = useState(null);
  const chatScrollRef = useRef(null);
  const inputRef = useRef(null);
  const autocompleteDebounceRef = useRef(null);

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
    pendingMessageRef.current = pendingMessage;
  }, [pendingMessage]);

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

  // Get user ID from authenticated user
  const getUserId = () => {
    if (user && user.id) {
      return user.id;
    }
    // Fallback (should not happen if auth is working)
    console.warn('No authenticated user, cannot get user ID');
    return null;
  };

  // Fetch resources and prompts early (not just on chat route)
  useEffect(() => {
    console.log('useEffect running for resources/prompts fetch');
    const fetchResourcesAndPrompts = async () => {
      try {
        console.log('Fetching resources and prompts...');
        const resourcesResponse = await fetch(apiUrl('/api/resources'));
        console.log('Resources response status:', resourcesResponse.status);
        console.log('Resources content-type:', resourcesResponse.headers.get('content-type'));
        if (!resourcesResponse.ok) {
          console.error('Resources API failed:', resourcesResponse.status);
          return;
        }
        const resourcesData = await resourcesResponse.json();
        console.log('Resources fetched:', resourcesData);
        setResources(resourcesData);

        const promptsResponse = await fetch(apiUrl('/api/prompts'));
        console.log('Prompts response status:', promptsResponse.status);
        if (!promptsResponse.ok) {
          console.error('Prompts API failed:', promptsResponse.status);
          return;
        }
        const promptsData = await promptsResponse.json();
        console.log('Prompts fetched:', promptsData);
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
      console.log('Not on chat route, skipping WebSocket connection');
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
    
    console.log('Connecting to WebSocket for chat route:', wsUrl);
    socket.current = new ReconnectingWebSocket(wsUrl, null, {reconnectInterval: 3000});
    let authRefreshInFlight = false;

    socket.current.onopen = () => {
      console.log('WebSocket connected');
      setConnectionStatus('Connected');
      setReconnectionAttempts(0);
      setReconnectionError(null);

      // Send connect with the freshest token (may have been refreshed since socket creation)
      const connectToken = getLatestToken();
      const connectMessage = {
        type: 'connect',
        data: {
          token: connectToken, // JWT token for authentication
        },
      };
      console.log('Sending connect message with token');
      socket.current.send(JSON.stringify(connectMessage));
      
      // If we have a current chat ID when reconnecting, re-establish after tools are ready.
      // Use refs — the onopen closure would otherwise freeze stale toolsReady=false.
      const activeChatId = currentChatIdRef.current;
      if (activeChatId) {
        console.log('Reconnected with active chat, will re-establish chat:', activeChatId);
        const recheckInterval = setInterval(() => {
          if (toolsReadyRef.current && socket.current?.readyState === WebSocket.OPEN) {
            clearInterval(recheckInterval);
            const chatId = currentChatIdRef.current;
            if (!chatId) return;
            console.log('Tools ready after reconnect, re-establishing chat:', chatId);
            setChatReady(false);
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
      console.log('WebSocket disconnected');
      setConnectionStatus('Disconnected');
    };

    socket.current.onconnecting = () => {
      console.log('WebSocket connecting');
      setConnectionStatus('Connecting...');
    };

    socket.current.onmessage = (event) => {
      const data = JSON.parse(event.data);
      console.log("Received message:", data);
      
      // Validate message metadata for chat-specific messages
      const messageChatId = data.chat_id;
      const isGlobalMessage = ['session_info', 'ready', 'chat_ready', 'tool_loading_progress'].includes(data.type);
      
      // Use ref — onmessage closes over the chat id from socket connect time, so after
      // New Chat the stale id would drop replies and leave "Sparky is thinking..." stuck.
      const activeChatId = currentChatIdRef.current;
      if (messageChatId && activeChatId && messageChatId !== activeChatId && !isGlobalMessage) {
        console.warn(`Ignoring message for chat ${messageChatId}, current chat is ${activeChatId}`);
        return;
      }
      
      switch (data.type) {
        case 'session_info':
          // Session info no longer needed - connection is established
          break;
        
        case 'tool_loading_progress':
          // Update tool loading progress
          console.log('Tool loading progress:', data.data);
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
          console.log('Tools ready, session ready for chats');
          setToolsReady(true);
          toolsReadyRef.current = true;
          setTotalTools(data.data.tools_loaded);
          
          // Refetch resources and prompts now that tools are loaded
          const refetchResourcesAndPrompts = async () => {
            try {
              console.log('Refetching resources and prompts after tools loaded...');
              const resourcesResponse = await fetch(apiUrl('/api/resources'));
              if (resourcesResponse.ok) {
                const resourcesData = await resourcesResponse.json();
                console.log('Resources refetched:', resourcesData.length, 'items');
                setResources(resourcesData);
              }

              const promptsResponse = await fetch(apiUrl('/api/prompts'));
              if (promptsResponse.ok) {
                const promptsData = await promptsResponse.json();
                console.log('Prompts refetched:', promptsData.length, 'items');
                setPrompts(promptsData);
              }
            } catch (error) {
              console.error('Error refetching resources/prompts:', error);
            }
          };
          refetchResourcesAndPrompts();

          // Reconnect re-bind is handled by the onopen interval (avoids dual switch_chat).
          
          // If there's a pending message, create a chat and send it
          if (pendingMessageRef.current && !currentChatIdRef.current) {
            console.log('Tools ready, creating chat for pending message');
            handleNewChat();
          }
          break;
        
        case 'chat_ready':
          // Chat is ready for messages
          console.log('Chat ready:', data.data.chat_id);
          setChatReady(true); // Mark chat as ready - messages can now be sent
          setIsLoadingChat(false); // Clear loading state
          if (data.data.model) {
            setCurrentModel(data.data.model);
            setUserChats((prev) =>
              prev.map((chat) =>
                chat.chat_id === data.data.chat_id
                  ? { ...chat, model: data.data.model }
                  : chat
              )
            );
          }
          
          // Refresh chat list to show the new/updated chat
          const userId = getUserId();
          setTimeout(() => fetchUserChats(userId), 1000);
          
          // Use ref so duplicate chat_ready (start_chat + switch_chat race) cannot
          // resend the same pending message after setPendingMessage(null).
          const pending = pendingMessageRef.current;
          if (pending) {
            pendingMessageRef.current = null;
            setPendingMessage(null);
            console.log('Sending pending message:', pending);
            setChatMessages(prev => [...prev, { role: 'user', text: pending }]);
            socket.current.send(JSON.stringify({ type: 'message', data: { text: pending } }));
            setIsTyping(true);
          }
          
          // Process any queued messages
          if (messageQueue.length > 0) {
            console.log('Processing queued messages:', messageQueue.length);
            messageQueue.forEach((queuedMsg) => {
              console.log('Sending queued message:', queuedMsg.text.substring(0, 50));
              setChatMessages(prev => [...prev, { role: 'user', text: queuedMsg.text, attachments: queuedMsg.attachments }]);
              socket.current.send(JSON.stringify({ type: 'message', data: queuedMsg.data }));
            });
            setMessageQueue([]); // Clear the queue
            setIsTyping(true);
          }
          break;
          
        case 'message':
          setIsTyping(false); // Stop typing on actual message
          {
            const replyText = (data.data && data.data.text) || '';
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
              console.log('Preparing text for speech:', textForSpeech.substring(0, 100));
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
          }
          setChatMessages(prev => [...prev, { role: 'error', text: data.data.message }]);
          playSound('error');
          break;
        
        case 'token_usage':
          // Update token usage display
          console.log('Received token usage:', data.data);
          setTokenUsage({
            input_tokens: data.data.input_tokens || 0,
            output_tokens: data.data.output_tokens || 0,
            total_tokens: data.data.total_tokens || 0,
            cached_tokens: data.data.cached_tokens
          });
          break;
        
        case 'token_estimate':
          // Accumulate estimated tokens
          console.log('Received token estimate:', data.data);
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
          console.log("Unknown message type:", data.type);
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
  }, [isOnChatRoute, token, refreshAccessToken, logout]); // Reconnect on chat-route enter/leave or auth change

  // Fetch chats on mount
  useEffect(() => {
    const userId = getUserId();
    fetchUserChats(userId);
  }, []);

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

  const handleModelChange = useCallback(async (event) => {
    const nextModel = event.target.value;
    if (!currentChatId || !nextModel || nextModel === currentModel) {
      return;
    }
    const previous = currentModel;
    setCurrentModel(nextModel);
    setModelUpdating(true);
    try {
      const userId = getUserId();
      await updateChatModel(userId, currentChatId, nextModel);
      setUserChats((prev) =>
        prev.map((chat) =>
          chat.chat_id === currentChatId ? { ...chat, model: nextModel } : chat
        )
      );
      playSound?.('success');
    } catch (error) {
      console.error('Failed to update chat model:', error);
      setCurrentModel(previous);
      playSound?.('error');
      alert(error.message || 'Failed to switch model');
    } finally {
      setModelUpdating(false);
    }
  }, [currentChatId, currentModel, playSound]);
  
  // Handle URL changes - load chat from URL if different from current.
  // Include currentChatId so handleNewChat's optimistic set+navigate does not
  // also fire switch_chat for the same id mid-start_chat.
  useEffect(() => {
    if (urlChatId && urlChatId !== currentChatId && toolsReady) {
      console.log('URL chat ID changed, loading chat:', urlChatId);
      handleSwitchChat(urlChatId);
    }
  }, [urlChatId, currentChatId, toolsReady]); // eslint-disable-line react-hooks/exhaustive-deps

  // Refresh chats after sending a message (to get auto-named chats)
  // Only trigger on first few messages to avoid constant refetching
  useEffect(() => {
    if (chatMessages.length > 0 && chatMessages.length <= 5 && currentChatId) {
      const userId = getUserId();
      // Debounce the fetch to avoid too many requests
      const timer = setTimeout(() => {
        fetchUserChats(userId);
      }, 3000); // Increased delay
      return () => clearTimeout(timer);
    }
  }, [chatMessages.length, currentChatId, fetchUserChats]);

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
      console.log('Prompt autocomplete - query:', query, 'prompts available:', prompts?.length || 0);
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
        
        if (inputRef.current) {
          const rect = inputRef.current.getBoundingClientRect();
          const spaceBelow = window.innerHeight - rect.bottom;
          const spaceAbove = rect.top;
          
          if (spaceBelow < 320 && spaceAbove > spaceBelow) {
            setAutocompletePosition({ 
              bottom: window.innerHeight - rect.top + 8,
              showAbove: true 
            });
          } else {
            setAutocompletePosition({ 
              bottom: null,
              showAbove: false 
            });
          }
        }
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

  const sendMessage = useCallback(async () => {
    const messageToSend = inputValue.trim();
    
    // Get successfully uploaded files
    const uploadedFiles = attachedFiles.filter(f => !f.uploading && !f.error && f.file_id);
    
    // Require either a message or successfully uploaded files
    if (!messageToSend && uploadedFiles.length === 0) return;

    // Check if any files are still uploading
    const stillUploading = attachedFiles.some(f => f.uploading);
    if (stillUploading) {
      console.log('Waiting for files to finish uploading...');
      setChatMessages(prev => [...prev, { 
        role: 'system', 
        text: 'Please wait for files to finish uploading...' 
      }]);
      return;
    }

    // If no chat is selected, create a new chat first
    if (!currentChatId) {
      console.log('No chat selected, creating new chat with first message');
      setPendingMessage(messageToSend);
      setInputValue('');
      
      // Check if tools are ready before creating chat
      if (toolsReady) {
        handleNewChat();
      } else {
        console.log('Waiting for tools to be ready...');
      }
      return;
    }

    // Build message text - include file names if no text provided
    let finalText = messageToSend;
    if (!finalText && uploadedFiles.length > 0) {
      finalText = `[Attached ${uploadedFiles.length} file${uploadedFiles.length > 1 ? 's' : ''}: ${uploadedFiles.map(f => f.name).join(', ')}]`;
    }

    let messageData = { text: finalText };

    // Add file IDs if we have uploaded files
    if (uploadedFiles.length > 0) {
      // For now, send the first file_id (backend currently supports one)
      // TODO: Update backend to support multiple file_ids
      messageData.file_id = uploadedFiles[0].file_id;
      console.log('Sending message with file attachments:', uploadedFiles.map(f => f.file_id));
    }

    // Store message with attachment info
    const userMessage = { 
      role: 'user', 
      text: finalText,
      attachments: uploadedFiles.map(f => ({ 
        name: f.name, 
        file_id: f.file_id,
        description: f.description,
        size: f.size
      }))
    };

    // CRITICAL FIX: Check if chat is ready before sending
    if (!chatReady) {
      console.log('Chat not ready yet, queuing message:', finalText.substring(0, 50));
      // Queue the message to be sent when chat_ready is received
      setMessageQueue(prev => [...prev, { text: finalText, data: messageData, attachments: userMessage.attachments }]);
      // Still show the message in the UI optimistically
      setChatMessages(prev => [...prev, userMessage]);
      
      // Clear input and attachments
      setInputValue('');
      setAutocompleteType(null);
      setAutocompleteItems([]);
      setAttachedFiles([]);
      return;
    }

    // Chat is ready, send immediately
    setChatMessages(prev => [...prev, userMessage]);
    
    // Reset estimated tokens to current actual usage (starting point for new estimates)
    setEstimatedTokens(tokenUsage.total_tokens);
    
    socket.current.send(JSON.stringify({ type: 'message', data: messageData }));
    
    // Play send sound
    playSound('notification');
    
    // Show typing indicator
    setIsTyping(true);

    setInputValue('');
    setAutocompleteType(null);
    setAutocompleteItems([]);
    setAttachedFiles([]);  // Clear attachments after sending
  }, [inputValue, attachedFiles, currentChatId, chatReady, messageQueue, tokenUsage, toolsReady, socket, playSound]);

  // Handle speech transcript (sends directly via WebSocket)
  const handleSpeechTranscript = useCallback((transcript) => {
    console.log('[App] ===== handleSpeechTranscript CALLED =====');
    console.log('[App] Speech transcript received:', transcript);
    console.log('[App] Socket state:', socket.current?.readyState);
    console.log('[App] Current chat ID:', currentChatId);
    console.log('[App] Chat ready:', chatReady);
    console.log('[App] Tools ready:', toolsReady);
    
    if (!transcript || !transcript.trim()) {
      console.log('[App] Empty transcript, skipping');
      return;
    }
    
    // Send directly to WebSocket without touching input field
    if (!socket.current) {
      console.error('[App] Socket is null!');
      return;
    }
    
    if (socket.current.readyState !== WebSocket.OPEN) {
      console.error('[App] Socket not open, state:', socket.current.readyState);
      return;
    }
    
    const messageData = { text: transcript.trim() };
    const userMessage = { role: 'user', text: transcript.trim() };
    
    // If no chat is selected, create a new chat first
    if (!currentChatId) {
      console.log('[App] No chat, creating one for speech message');
      setPendingMessage(transcript.trim());
      if (toolsReady) {
        handleNewChat();
      }
      return;
    }
    
    // Check if chat is ready
    if (!chatReady) {
      console.log('[App] Chat not ready, queuing speech message');
      setMessageQueue(prev => [...prev, { text: transcript.trim(), data: messageData, attachments: [] }]);
      setChatMessages(prev => [...prev, userMessage]);
      return;
    }
    
    // Send the message directly
    console.log('[App] ✅ Sending speech message via WebSocket:', messageData);
    setChatMessages(prev => [...prev, userMessage]);
    setEstimatedTokens(tokenUsage.total_tokens);
    socket.current.send(JSON.stringify({ type: 'message', data: messageData }));
    playSound('notification');
    setIsTyping(true);
    console.log('[App] ===== Message sent successfully =====');
  }, [socket, currentChatId, chatReady, toolsReady, tokenUsage, playSound, handleNewChat, setChatMessages, setMessageQueue, setEstimatedTokens, setIsTyping, setPendingMessage]);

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

    if (event.key === 'Enter' && !event.shiftKey) {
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

  return (
    <React.Fragment>
      {isHomePage ? (
        <Home />
      ) : (
            <Box sx={{ display: 'flex', height: '100vh', bgcolor: 'background.default' }}>
            {/* Splash Screen - shown while tools are loading */}
            {!toolsReady && <SplashScreen toolsLoading={toolsLoading} totalTools={totalTools} />}

            {/* Top App Bar */}
        <AppBar
        position="fixed"
        sx={{
          zIndex: (theme) => theme.zIndex.drawer + 1,
          bgcolor: '#0f1419',
          boxShadow: 'none',
          borderBottom: '1px solid rgba(31, 41, 55, 0.5)',
        }}
      >
        {/* Token Usage Progress Bar */}
        <Box
          sx={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            height: '3px',
            bgcolor: 'rgba(255, 255, 255, 0.05)',
            cursor: 'pointer',
            transition: 'height 0.2s',
            '&:hover': {
              height: '4px',
            },
          }}
          title={`Token Usage: ${tokenUsage.total_tokens.toLocaleString()} / ${maxTokens.toLocaleString()} (${((tokenUsage.total_tokens / maxTokens) * 100).toFixed(2)}%)\nEstimated: ${estimatedTokens.toLocaleString()}\nInput: ${tokenUsage.input_tokens.toLocaleString()} | Output: ${tokenUsage.output_tokens.toLocaleString()}${tokenUsage.cached_tokens ? ` | Cached: ${tokenUsage.cached_tokens.toLocaleString()}` : ''}`}
        >
          {/* Estimated tokens outline (extends ahead) */}
          <Box
            sx={{
              position: 'absolute',
              top: 0,
              left: 0,
              height: '100%',
              width: `${Math.min((estimatedTokens / maxTokens) * 100, 100)}%`,
              border: '1px solid',
              borderColor: estimatedTokens / maxTokens > 0.9 ? 'rgba(239, 68, 68, 0.4)' : estimatedTokens / maxTokens > 0.7 ? 'rgba(245, 158, 11, 0.4)' : 'rgba(59, 130, 246, 0.4)',
              boxSizing: 'border-box',
              transition: 'width 0.3s ease-in-out, border-color 0.3s',
              pointerEvents: 'none',
            }}
          />
          {/* Actual tokens filled (solid) */}
          <Box
            sx={{
              position: 'absolute',
              top: 0,
              left: 0,
              height: '100%',
              width: `${Math.min((tokenUsage.total_tokens / maxTokens) * 100, 100)}%`,
              bgcolor: tokenUsage.total_tokens / maxTokens > 0.9 ? '#ef4444' : tokenUsage.total_tokens / maxTokens > 0.7 ? '#f59e0b' : '#3b82f6',
              transition: 'width 0.3s ease-in-out, background-color 0.3s',
              boxShadow: tokenUsage.total_tokens > 0 ? '0 0 8px rgba(59, 130, 246, 0.6)' : 'none',
              pointerEvents: 'none',
            }}
          />
        </Box>
        <Toolbar>
          {/* Sidebar toggle button - always visible */}
          <IconButton
            color="inherit"
            aria-label="toggle sidebar"
            edge="start"
            onClick={() => isMobile ? setMobileLeftDrawerOpen(!mobileLeftDrawerOpen) : setLeftSidebarOpen(!leftSidebarOpen)}
            sx={{ mr: 2 }}
          >
            <MenuIcon />
          </IconButton>
          <Box 
            sx={{ 
              display: 'flex', 
              alignItems: 'center', 
              flexGrow: 1,
              cursor: 'pointer',
              '&:hover': { opacity: 0.8 },
              transition: 'opacity 0.2s',
            }}
            onClick={() => navigate('/chat')}
          >
            <Box
              component="img"
              src="/robot-logo.svg"
              alt="Sparky"
              sx={{
                height: 32,
                width: 32,
                mr: 2,
              }}
            />
            <Typography 
              variant={isSmallMobile ? "body1" : "h6"} 
              noWrap 
              component="div" 
              sx={{ fontWeight: 600 }}
            >
              {isSmallMobile ? "Sparky" : "Sparky Studio"}
            </Typography>
          </Box>
          {currentChatId && (
            <FormControl
              size="small"
              sx={{
                minWidth: isSmallMobile ? 120 : 180,
                mr: 1,
                '& .MuiOutlinedInput-root': {
                  color: 'text.primary',
                  bgcolor: 'rgba(255,255,255,0.04)',
                  '& fieldset': { borderColor: 'rgba(255,255,255,0.12)' },
                },
              }}
            >
              <Select
                value={currentModel || defaultModel}
                onChange={handleModelChange}
                disabled={modelUpdating || !chatReady}
                displayEmpty
                inputProps={{ 'aria-label': 'Chat model' }}
              >
                {(availableModels.length
                  ? availableModels
                  : [{ id: defaultModel, display_name: defaultModel }]
                ).map((model) => (
                  <MenuItem key={model.id} value={model.id}>
                    {model.display_name || model.id}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          <IconButton
            onClick={() => setShowHelpModal(true)}
            title="Help (Ctrl+H)"
            size="small"
            sx={{ color: 'text.primary' }}
          >
            <HelpIcon fontSize={isSmallMobile ? "small" : "medium"} />
          </IconButton>
        </Toolbar>
      </AppBar>

      {/* Left Sidebar */}
      <Drawer
        variant={isMobile ? "temporary" : "persistent"}
        open={isMobile ? mobileLeftDrawerOpen : leftSidebarOpen}
        onClose={() => setMobileLeftDrawerOpen(false)}
        ModalProps={{
          keepMounted: true, // Better open performance on mobile
        }}
        sx={{
          width: SIDEBAR_WIDTH,
          flexShrink: 0,
          '& .MuiDrawer-paper': {
            width: SIDEBAR_WIDTH,
            boxSizing: 'border-box',
            bgcolor: '#0f1419',
            borderRight: '1px solid rgba(31, 41, 55, 0.3)',
          },
        }}
      >
        <Toolbar /> {/* Spacer for AppBar */}
        
        <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
          {/* Chat History (Scrollable) */}
          <Box sx={{ flex: 1, overflowY: 'auto', px: 2, py: 1 }}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
              <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                RECENT CHATS
              </Typography>
              <IconButton 
                size="small" 
                onClick={handleNewChat}
                title="New Chat"
                sx={{ color: 'primary.main' }}
              >
                <ChatIcon fontSize="small" />
              </IconButton>
            </Box>
            <List dense sx={{ mt: 1 }}>
                {userChats.map((chat) => (
                  <ListItem 
                    key={chat.chat_id} 
                    disablePadding
                    secondaryAction={
                      renamingChatId === chat.chat_id ? (
                        <Box sx={{ display: 'flex', gap: 0.5 }}>
                          <IconButton 
                            size="small"
                            onClick={() => handleRenameChat(chat.chat_id, renameValue)}
                            sx={{ color: 'primary.main' }}
                            title="Save"
                          >
                            <SendIcon fontSize="small" />
                          </IconButton>
                          <IconButton 
                            size="small"
                            onClick={() => {
                              setRenamingChatId(null);
                              setRenameValue('');
                            }}
                            sx={{ color: 'text.secondary' }}
                            title="Cancel"
                          >
                            <CloseIcon fontSize="small" />
                          </IconButton>
                        </Box>
                      ) : (
                        <IconButton 
                          size="small"
                          onClick={(e) => {
                            e.stopPropagation();
                            setActionMenuAnchor(e.currentTarget);
                            setActionMenuChatId(chat.chat_id);
                          }}
                          sx={{ color: 'text.secondary' }}
                          title="More actions"
                          disabled={isLoadingChat}
                        >
                          <MoreVertIcon fontSize="small" />
                        </IconButton>
                      )
                    }
                  >
                    <ListItemButton 
                      sx={{ borderRadius: 1, fontSize: '0.875rem' }}
                      selected={currentChatId === chat.chat_id}
                      onClick={() => handleSwitchChat(chat.chat_id)}
                      disabled={isLoadingChat}
                    >
                      {renamingChatId === chat.chat_id ? (
                        <TextField
                          value={renameValue}
                          onChange={(e) => setRenameValue(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              handleRenameChat(chat.chat_id, renameValue);
                            } else if (e.key === 'Escape') {
                              setRenamingChatId(null);
                              setRenameValue('');
                            }
                          }}
                          size="small"
                          fullWidth
                          autoFocus
                          onClick={(e) => e.stopPropagation()}
                        />
                      ) : (
                        <ListItemText 
                          primary={chat.chat_name} 
                          secondary={`Updated: ${new Date(chat.updated_at).toLocaleDateString()}`}
                          primaryTypographyProps={{ variant: 'body2', noWrap: true }}
                          secondaryTypographyProps={{ variant: 'caption' }}
                        />
                      )}
                    </ListItemButton>
                  </ListItem>
                ))}
                {userChats.length === 0 && (
                  <ListItem>
                    <ListItemText 
                      primary="No chats yet" 
                      secondary="Click + to start a new chat"
                      primaryTypographyProps={{ variant: 'body2', color: 'text.secondary' }}
                      secondaryTypographyProps={{ variant: 'caption' }}
                    />
                  </ListItem>
                )}
              </List>

            {/* Archived Chats Section */}
            <Box sx={{ mt: 2 }}>
              <Box 
                sx={{ 
                  display: 'flex', 
                  justifyContent: 'space-between', 
                  alignItems: 'center', 
                  mb: 1,
                  cursor: 'pointer',
                  '&:hover': { bgcolor: 'rgba(255, 255, 255, 0.05)' },
                  borderRadius: 1,
                  px: 1,
                  py: 0.5,
                }}
                onClick={() => {
                  setShowArchivedChats(!showArchivedChats);
                  if (!showArchivedChats) {
                    const userId = getUserId();
                    fetchArchivedChats(userId);
                  }
                }}
              >
                <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
                  ARCHIVED CHATS
                </Typography>
                <IconButton size="small" sx={{ color: 'text.secondary' }}>
                  {showArchivedChats ? <ExpandMoreIcon fontSize="small" /> : <ChevronRightIcon fontSize="small" />}
                </IconButton>
              </Box>
              <Collapse in={showArchivedChats}>
                <List dense>
                  {archivedChats.map((chat) => (
                    <ListItem 
                      key={chat.chat_id} 
                      disablePadding
                      secondaryAction={
                        <IconButton 
                          size="small"
                          onClick={(e) => {
                            e.stopPropagation();
                            setActionMenuAnchor(e.currentTarget);
                            setActionMenuChatId(chat.chat_id);
                          }}
                          sx={{ color: 'text.secondary' }}
                          title="More actions"
                        >
                          <MoreVertIcon fontSize="small" />
                        </IconButton>
                      }
                    >
                      <ListItemButton 
                        sx={{ borderRadius: 1, fontSize: '0.875rem', opacity: 0.7 }}
                        selected={currentChatId === chat.chat_id}
                        onClick={() => handleSwitchChat(chat.chat_id)}
                      >
                        <ListItemText 
                          primary={chat.chat_name} 
                          secondary={`Archived: ${new Date(chat.updated_at).toLocaleDateString()}`}
                          primaryTypographyProps={{ variant: 'body2', noWrap: true }}
                          secondaryTypographyProps={{ variant: 'caption' }}
                        />
                      </ListItemButton>
                    </ListItem>
                  ))}
                  {archivedChats.length === 0 && (
                    <ListItem>
                      <ListItemText 
                        primary="No archived chats" 
                        primaryTypographyProps={{ variant: 'body2', color: 'text.secondary' }}
                      />
                    </ListItem>
                  )}
                </List>
              </Collapse>
            </Box>
          </Box>

          {/* Bottom Section - Settings & Profile */}
          <Box sx={{ borderTop: '1px solid', borderColor: 'divider' }}>
            <List>
              <ListItem disablePadding>
                <ListItemButton onClick={() => setShowSettingsModal(true)}>
                  <ListItemIcon>
                    <SettingsIcon sx={{ color: 'text.secondary' }} />
                  </ListItemIcon>
                  <ListItemText primary="Settings" />
                </ListItemButton>
              </ListItem>
              
              <ListItem disablePadding>
                <ListItemButton onClick={() => setShowUserModal(true)}>
                  <ListItemIcon>
                    <Avatar sx={{ width: 32, height: 32, bgcolor: 'primary.main', fontSize: '0.875rem' }}>
                      {user ? (user.username ? user.username.substring(0, 2).toUpperCase() : 'U') : <PersonIcon fontSize="small" />}
                    </Avatar>
                  </ListItemIcon>
                  <ListItemText 
                    primary={user ? user.username : "User Profile"} 
                    secondary={user ? user.email : "Not logged in"}
                    primaryTypographyProps={{ variant: 'body2' }}
                    secondaryTypographyProps={{ variant: 'caption' }}
                  />
                </ListItemButton>
              </ListItem>
            </List>
          </Box>
        </Box>
      </Drawer>

      {/* Main Content Area */}
      <Box
        component="main"
        sx={{
          flexGrow: 1,
          display: 'flex',
          flexDirection: 'column',
          height: '100vh',
          overflow: 'hidden',
          position: 'relative',
          width: isMobile ? '100%' : leftSidebarOpen ? `calc(100% - ${SIDEBAR_WIDTH}px)` : '100%',
          marginLeft: isMobile ? 0 : leftSidebarOpen ? 0 : 0,
          transition: theme.transitions.create(['width', 'margin'], {
            easing: theme.transitions.easing.sharp,
            duration: theme.transitions.duration.leavingScreen,
          }),
        }}
      >
        <Toolbar /> {/* Spacer for AppBar */}

        {/* Loading Overlay - covers entire chat panel including prompt */}
        {(isLoadingChat || (currentChatId && !chatReady)) && (
          <Box
            sx={{
              position: 'absolute',
              top: 64,
              left: 0,
              right: 0,
              bottom: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              bgcolor: 'rgba(10, 14, 26, 0.9)',
              backdropFilter: 'blur(8px)',
              zIndex: 1500,
            }}
          >
            <Box sx={{ textAlign: 'center' }}>
              <Box
                sx={{
                  width: 40,
                  height: 40,
                  borderRadius: '50%',
                  border: '4px solid rgba(59, 130, 246, 0.2)',
                  borderTopColor: '#3b82f6',
                  animation: 'spin 1s linear infinite',
                  mx: 'auto',
                  mb: 2,
                  '@keyframes spin': {
                    '0%': { transform: 'rotate(0deg)' },
                    '100%': { transform: 'rotate(360deg)' },
                  },
                }}
              />
              <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                {isLoadingChat ? 'Loading chat...' : 'Connecting to chat...'}
              </Typography>
            </Box>
          </Box>
        )}

        {/* Chat Messages */}
        <Box
          ref={chatScrollRef}
          sx={{
            flex: 1,
            overflowY: 'auto',
            p: isSmallMobile ? 1.5 : isMobile ? 2 : 3,
            pb: isMobile ? '180px' : isSmallMobile ? 1.5 : isMobile ? 2 : 3,
            maxWidth: '900px',
            width: '100%',
            mx: 'auto',
          }}
        >
          <Stack spacing={1.5}>
            {chatMessages.map((message, index) => (
              <ChatMessage 
                key={`msg-${index}-${message.text?.substring(0, 20) || message.toolName || index}`}
                role={message.role} 
                text={message.text} 
                attachments={message.attachments}
                toolName={message.toolName}
                args={message.args}
                result={message.result}
                status={message.status}
                toolData={message.toolData}
              />
            ))}
            
            {/* Typing Indicator */}
            {isTyping && (
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 1,
                  p: 2,
                  maxWidth: '200px',
                }}
              >
                <Box
                  sx={{
                    display: 'flex',
                    gap: 0.5,
                    alignItems: 'center',
                  }}
                >
                  <Box
                    sx={{
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      bgcolor: 'primary.main',
                      animation: 'pulse 1.4s ease-in-out infinite',
                      '@keyframes pulse': {
                        '0%, 80%, 100%': {
                          opacity: 0.3,
                          transform: 'scale(0.8)',
                        },
                        '40%': {
                          opacity: 1,
                          transform: 'scale(1)',
                        },
                      },
                    }}
                  />
                  <Box
                    sx={{
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      bgcolor: 'primary.main',
                      animation: 'pulse 1.4s ease-in-out 0.2s infinite',
                      '@keyframes pulse': {
                        '0%, 80%, 100%': {
                          opacity: 0.3,
                          transform: 'scale(0.8)',
                        },
                        '40%': {
                          opacity: 1,
                          transform: 'scale(1)',
                        },
                      },
                    }}
                  />
                  <Box
                    sx={{
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      bgcolor: 'primary.main',
                      animation: 'pulse 1.4s ease-in-out 0.4s infinite',
                      '@keyframes pulse': {
                        '0%, 80%, 100%': {
                          opacity: 0.3,
                          transform: 'scale(0.8)',
                        },
                        '40%': {
                          opacity: 1,
                          transform: 'scale(1)',
                        },
                      },
                    }}
                  />
                </Box>
                <Typography variant="caption" sx={{ color: 'text.secondary', fontStyle: 'italic' }}>
                  {chatMessages.some((m) => m.role === 'tool_use' || m.role === 'tool')
                    ? 'Running tools...'
                    : 'Sparky is thinking...'}
                </Typography>
              </Box>
            )}
          </Stack>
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

        {/* Input Area - Sleeker design */}
        <Box
          sx={{
            p: isSmallMobile ? 1 : isMobile ? 1.5 : 3,
            pb: isMobile ? 'max(env(safe-area-inset-bottom), 8px)' : isSmallMobile ? 1 : isMobile ? 1.5 : 3,
            maxWidth: isMobile ? '100%' : '900px',
            width: '100%',
            mx: 'auto',
            position: isMobile ? 'fixed' : 'relative',
            bottom: isMobile ? 0 : 'auto',
            left: isMobile ? 0 : 'auto',
            right: isMobile ? 0 : 'auto',
            bgcolor: isMobile ? 'background.default' : 'transparent',
            zIndex: isMobile ? 1000 : 'auto',
            borderTop: isMobile ? '1px solid rgba(31, 41, 55, 0.5)' : 'none',
            boxShadow: isMobile ? '0 -4px 12px rgba(0, 0, 0, 0.3)' : 'none',
          }}
        >
          {/* Connection Status Indicator */}
          <Box
            sx={{
              position: 'absolute',
              bottom: 'calc(100% + 8px)',
              right: isSmallMobile ? 4 : 12,
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              zIndex: 1000,
              transition: 'all 0.3s ease',
              '&:hover .status-text': {
                opacity: isSmallMobile ? 0 : 1,
                maxWidth: isSmallMobile ? 0 : '200px',
              }
            }}
          >
            <Box
              className="status-text"
              sx={{
                opacity: 0,
                maxWidth: 0,
                overflow: 'hidden',
                transition: 'all 0.3s ease',
                whiteSpace: 'nowrap',
                fontSize: '0.875rem',
                color: 'text.secondary',
                bgcolor: 'rgba(15, 20, 25, 0.95)',
                backdropFilter: 'blur(10px)',
                px: 2,
                py: 1,
                borderRadius: 2,
                border: '1px solid rgba(255, 255, 255, 0.1)',
              }}
            >
              {connectionStatus}
              {reconnectionError && (
                <Box component="span" sx={{ color: 'error.main', display: 'block', mt: 0.5 }}>
                  {reconnectionError}
                </Box>
              )}
            </Box>
            <Box
              sx={{
                width: 10,
                height: 10,
                borderRadius: '50%',
                backgroundColor: 
                  connectionStatus === 'Connected' ? '#10b981' : 
                  connectionStatus === 'Disconnected' ? '#ef4444' : 
                  '#f59e0b',
                boxShadow: connectionStatus === 'Connected' 
                  ? '0 0 12px rgba(16, 185, 129, 0.8)' 
                  : connectionStatus === 'Disconnected'
                  ? '0 0 12px rgba(239, 68, 68, 0.8)'
                  : '0 0 12px rgba(245, 158, 11, 0.8)',
                animation: connectionStatus === 'Connecting...' ? 'pulse 2s ease-in-out infinite' : 'none',
                '@keyframes pulse': {
                  '0%, 100%': {
                    opacity: 1,
                    transform: 'scale(1)',
                  },
                  '50%': {
                    opacity: 0.5,
                    transform: 'scale(1.2)',
                  },
                },
              }}
            />
          </Box>
          
          <Box sx={{ position: 'relative' }}>
            {/* File Attachments Display */}
            {attachedFiles.length > 0 && (
              <Box sx={{ 
                mb: 1, 
                display: 'flex', 
                flexWrap: 'wrap', 
                gap: 1,
                p: 1,
                bgcolor: 'rgba(17, 24, 39, 0.4)',
                borderRadius: 2,
              }}>
                {attachedFiles.map((file) => (
                  <Chip
                    key={file.id}
                    icon={file.uploading ? <CircularProgress size={16} /> : file.error ? <ErrorIcon /> : <FileIcon />}
                    label={`${file.name} ${file.error ? '(Failed)' : ''}`}
                    onDelete={() => removeAttachment(file.id)}
                    size="small"
                    color={file.error ? 'error' : file.uploading ? 'default' : 'success'}
                    variant={file.uploading ? 'outlined' : 'filled'}
                    sx={{ 
                      maxWidth: 200,
                      '& .MuiChip-label': {
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }
                    }}
                  />
                ))}
              </Box>
            )}

            <TextField
              inputRef={inputRef}
              value={inputValue}
              onChange={handleInputChange}
              onKeyDown={handleKeyDown}
              onDrop={handleDrop}
              onDragOver={handleDragOver}
              onDragEnter={handleDragOver}
              onDragLeave={handleDragLeave}
              placeholder={
                isDragging 
                  ? "Drop files here..." 
                  : isSmallMobile 
                    ? "Type a message..." 
                    : "Start typing a prompt... (/ for commands, @ for resources, Ctrl+H for help)"
              }
              multiline
              minRows={1}
              maxRows={isSmallMobile ? 4 : 8}
              fullWidth
              variant="outlined"
              size={isSmallMobile ? "small" : "medium"}
              InputProps={{
                startAdornment: !isSmallMobile && (
                  <InputAdornment position="start">
                    <IconButton
                      onClick={() => document.getElementById('file-upload').click()}
                      size="small"
                      sx={{ color: attachedFiles.length > 0 ? 'success.main' : 'text.secondary' }}
                      title="Attach files"
                    >
                      <AttachFileIcon fontSize="small" />
                    </IconButton>
                  </InputAdornment>
                ),
                endAdornment: (
                  <InputAdornment position="end">
                    {isSmallMobile && (
                      <IconButton
                        onClick={() => document.getElementById('file-upload').click()}
                        size="small"
                        sx={{ 
                          color: attachedFiles.length > 0 ? 'success.main' : 'text.secondary',
                          mr: 0.5
                        }}
                        title="Attach files"
                      >
                        <AttachFileIcon fontSize="small" />
                      </IconButton>
                    )}
                    {/* Speech Input */}
                    <SpeechInput
                      onTranscript={handleSpeechTranscript}
                      disabled={connectionStatus !== 'Connected'}
                      language={settings.speechLanguage}
                      pauseWhileAssistantSpeaks={isAssistantSpeaking}
                      sx={{ mr: 0.5 }}
                    />
                    <IconButton
                      onClick={sendMessage}
                      disabled={(!inputValue.trim() && attachedFiles.filter(f => f.file_id).length === 0) || connectionStatus !== 'Connected'}
                      edge="end"
                      size={isSmallMobile ? "small" : "medium"}
                      sx={{
                        color: (inputValue.trim() || attachedFiles.some(f => f.file_id)) && connectionStatus === 'Connected' ? 'primary.main' : 'text.disabled',
                        '&:hover': {
                          bgcolor: 'action.hover',
                        },
                      }}
                    >
                      <SendIcon fontSize={isSmallMobile ? "small" : "medium"} />
                    </IconButton>
                  </InputAdornment>
                ),
              }}
              sx={{
                '& .MuiOutlinedInput-root': {
                  bgcolor: isDragging ? 'rgba(59, 130, 246, 0.1)' : 'rgba(17, 24, 39, 0.6)',
                  backdropFilter: 'blur(10px)',
                  borderRadius: 4,
                  border: isDragging 
                    ? '2px dashed rgba(59, 130, 246, 0.8)' 
                    : attachedFiles.length > 0 
                      ? '1px solid rgba(34, 197, 94, 0.5)' 
                      : '1px solid rgba(255, 255, 255, 0.1)',
                  transition: 'all 0.2s',
                  '&:hover': {
                    border: isDragging 
                      ? '2px dashed rgba(59, 130, 246, 1)' 
                      : attachedFiles.length > 0 
                        ? '1px solid rgba(34, 197, 94, 0.7)' 
                        : '1px solid rgba(255, 255, 255, 0.2)',
                  },
                  '&.Mui-focused': {
                    border: '1px solid',
                    borderColor: attachedFiles.length > 0 ? 'success.main' : 'primary.main',
                    boxShadow: attachedFiles.length > 0 ? '0 0 0 2px rgba(34, 197, 94, 0.1)' : '0 0 0 2px rgba(59, 130, 246, 0.1)',
                  },
                },
                '& .MuiOutlinedInput-notchedOutline': {
                  border: 'none',
                },
              }}
            />
            {autocompleteType && autocompleteItems.length > 0 && (
              <AutocompleteDropdown
                items={autocompleteItems}
                selectedIndex={autocompleteSelectedIndex}
                onSelect={insertAutocompleteItem}
                onClose={() => {
                  setAutocompleteType(null);
                  setAutocompleteItems([]);
                }}
                type={autocompleteType}
                position={autocompletePosition}
              />
            )}
          </Box>
          <input
            type="file"
            id="file-upload"
            multiple
            style={{ display: 'none' }}
            onChange={handleFileChange}
          />
        </Box>
      </Box>

      {/* Action Menu for Chat Actions */}
      <Menu
        anchorEl={actionMenuAnchor}
        open={Boolean(actionMenuAnchor)}
        onClose={() => {
          setActionMenuAnchor(null);
          setActionMenuChatId(null);
        }}
        PaperProps={{
          sx: {
            bgcolor: '#1e293b',
            border: '1px solid rgba(255, 255, 255, 0.1)',
          }
        }}
      >
        {/* Show different actions based on whether chat is archived */}
        {archivedChats.some(chat => chat.chat_id === actionMenuChatId) ? [
          <MenuItem 
            key="unarchive"
            onClick={() => {
              handleUnarchiveChat(actionMenuChatId);
              setActionMenuAnchor(null);
              setActionMenuChatId(null);
            }}
            sx={{ gap: 1 }}
          >
            <UnarchiveIcon fontSize="small" />
            Unarchive
          </MenuItem>,
          <MenuItem 
            key="delete"
            onClick={() => {
              handleDeleteChat(actionMenuChatId);
              setActionMenuAnchor(null);
              setActionMenuChatId(null);
            }}
            sx={{ gap: 1, color: 'error.main' }}
          >
            <DeleteIcon fontSize="small" />
            Delete
          </MenuItem>
        ] : [
          <MenuItem 
            key="rename"
            onClick={() => {
              const chat = userChats.find(c => c.chat_id === actionMenuChatId);
              if (chat) {
                setRenamingChatId(chat.chat_id);
                setRenameValue(chat.chat_name);
              }
              setActionMenuAnchor(null);
              setActionMenuChatId(null);
            }}
            sx={{ gap: 1 }}
          >
            <EditIcon fontSize="small" />
            Rename
          </MenuItem>,
          <MenuItem 
            key="archive"
            onClick={() => {
              handleArchiveChat(actionMenuChatId);
              setActionMenuAnchor(null);
              setActionMenuChatId(null);
            }}
            sx={{ gap: 1 }}
          >
            <ArchiveIcon fontSize="small" />
            Archive
          </MenuItem>,
          <MenuItem 
            key="delete"
            onClick={() => {
              handleDeleteChat(actionMenuChatId);
              setActionMenuAnchor(null);
              setActionMenuChatId(null);
            }}
            sx={{ gap: 1, color: 'error.main' }}
          >
            <DeleteIcon fontSize="small" />
            Delete
          </MenuItem>
        ]}
      </Menu>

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
        onThemeChange={onThemeChange}
      />
      </Box>
      )}
    </React.Fragment>
  );
}

export default App;
