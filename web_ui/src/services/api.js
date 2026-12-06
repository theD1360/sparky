/**
 * API Service
 * Handles all HTTP API calls to the backend
 */

import { apiUrl } from '../config';

/**
 * Get auth headers from localStorage token
 * @returns {Object} Headers object with Authorization if token exists
 */
const getAuthHeaders = () => {
  const token = localStorage.getItem('access_token');
  if (token) {
    return {
      'Authorization': `Bearer ${token}`,
    };
  }
  return {};
};

/**
 * Error thrown for a non-2xx response. `status` lets callers (and the query client's retry rule)
 * tell a 401/403/404 from a transient failure; `detail` is the server's message when it sent one.
 */
export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail || null;
  }
}

export const errorMessage = (body, fallback) => {
  if (body && typeof body === 'object') {
    if (typeof body.detail === 'string') return body.detail;
    // FastAPI validation errors (422): detail is a list of { loc, msg, type }.
    if (Array.isArray(body.detail)) {
      const msgs = body.detail.map((d) => (d && typeof d.msg === 'string' ? d.msg : typeof d === 'string' ? d : null)).filter(Boolean);
      if (msgs.length) return msgs.join('; ');
    }
    if (typeof body.message === 'string') return body.message;
    if (typeof body.error === 'string') return body.error;
  }
  return fallback;
};

/**
 * JSON request against the API with the current access token.
 * Resolves with the parsed body (null when empty); rejects with an ApiError on a non-2xx response.
 * @param {string} path - Absolute API path
 * @param {{method?: string, body?: any, fallback?: string, signal?: AbortSignal}} [options]
 */
export const apiRequest = async (path, { method = 'GET', body, fallback, signal } = {}) => {
  const headers = { ...getAuthHeaders() };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(apiUrl(path), {
    method,
    headers,
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    ...(signal ? { signal } : {}),
  });
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (error) {
      data = null;
    }
  }
  if (!response.ok) {
    const detail = errorMessage(data, null);
    throw new ApiError(detail || fallback || `Request failed (${response.status})`, response.status, detail);
  }
  return data;
};

/**
 * Fetch available resources from the server
 * @returns {Promise<Array>} List of resources
 */
export const fetchResources = async () => {
  try {
    const response = await fetch(apiUrl('/api/resources'), {
      headers: getAuthHeaders(),
    });
    return await response.json();
  } catch (error) {
    console.error('Error fetching resources:', error);
    throw error;
  }
};

/**
 * Fetch available prompts from the server
 * @returns {Promise<Array>} List of prompts
 */
export const fetchPrompts = async () => {
  try {
    const response = await fetch(apiUrl('/api/prompts'), {
      headers: getAuthHeaders(),
    });
    return await response.json();
  } catch (error) {
    console.error('Error fetching prompts:', error);
    throw error;
  }
};

/**
 * Fetch user chats
 * @param {string} userId - User identifier
 * @param {boolean} includeArchived - Whether to include archived chats
 * @param {number} [limit] - Page size; the server defaults to 100
 * @returns {Promise<Object>} User chats data
 */
export const fetchUserChats = async (userId, includeArchived = false, limit) =>
  apiRequest(
    `/api/user/${encodeURIComponent(userId)}/chats?include_archived=${includeArchived}${
      limit ? `&limit=${limit}` : ''
    }`,
    {
      fallback: 'Failed to load chats',
    }
  );

/**
 * Load chat history/messages for a specific chat
 * @param {string} chatId - Chat identifier
 * @param {AbortSignal} signal - Optional abort signal for timeout
 * @returns {Promise<Object>} Chat messages data
 */
export const loadChatHistory = async (chatId, signal = null) => {
  try {
    const options = {
      headers: getAuthHeaders(),
      ...(signal ? { signal } : {}),
    };
    const response = await fetch(apiUrl(`/api/chats/${chatId}/messages`), options);
    
    if (response.ok) {
      return await response.json();
    } else {
      console.log('No history found for chat');
      return null;
    }
  } catch (error) {
    if (error.name === 'AbortError') {
      console.error('Loading chat history timed out after 10 seconds');
    } else {
      console.error('Error loading chat history:', error);
    }
    throw error;
  }
};

/**
 * Update chat name
 * @param {string} userId - User identifier
 * @param {string} chatId - Chat identifier
 * @param {string} newName - New chat name
 * @returns {Promise<void>}
 */
export const updateChatName = async (userId, chatId, newName) => {
  await apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}`, {
    method: 'PUT',
    body: { chat_name: newName },
    fallback: 'Failed to rename chat',
  });
};

/**
 * Delete a chat
 * @param {string} userId - User identifier
 * @param {string} chatId - Chat identifier
 * @returns {Promise<boolean>} Success status
 */
export const deleteChat = async (userId, chatId) => {
  await apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}`, {
    method: 'DELETE',
    fallback: 'Failed to delete chat',
  });
  return true;
};

/**
 * Archive a chat
 * @param {string} userId - User identifier
 * @param {string} chatId - Chat identifier
 * @returns {Promise<boolean>} Success status
 */
export const archiveChat = async (userId, chatId) => {
  await apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/archive`, {
    method: 'POST',
    fallback: 'Failed to archive chat',
  });
  return true;
};

/**
 * Unarchive a chat
 * @param {string} userId - User identifier
 * @param {string} chatId - Chat identifier
 * @returns {Promise<boolean>} Success status
 */
export const unarchiveChat = async (userId, chatId) => {
  await apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/unarchive`, {
    method: 'POST',
    fallback: 'Failed to unarchive chat',
  });
  return true;
};

/**
 * Upload a file
 * @param {File} file - File to upload
 * @param {string} chatId - Chat identifier
 * @param {string} userId - User identifier
 * @returns {Promise<Object>} Upload result with file_id
 */
export const uploadFile = async (file, chatId, userId) => {
  try {
    const formData = new FormData();
    formData.append('file', file);
    
    const uploadUrl = apiUrl(`/upload_file?chat_id=${chatId}&user_id=${userId}`);
    
    const response = await fetch(uploadUrl, {
      method: 'POST',
      headers: getAuthHeaders(),
      body: formData
    });
    
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || error.detail || 'Upload failed');
    }
    
    return await response.json();
  } catch (error) {
    console.error('Error uploading file:', error);
    throw error;
  }
};

/**
 * Record tool usage (analytics/tracking)
 * @param {string} toolName - Tool name
 * @param {Object} toolArgs - Tool arguments
 * @param {any} result - Tool result
 * @returns {Promise<void>}
 */
export const recordToolUsage = async (toolName, toolArgs, result) => {
  try {
    await fetch(apiUrl('/record_tool_usage'), {
      method: 'POST',
      headers: { 
        'Content-Type': 'application/json',
        ...getAuthHeaders(),
      },
      body: JSON.stringify({
        tool_name: toolName,
        tool_args: toolArgs,
        result: result,
      })
    });
  } catch (error) {
    console.error('Error recording tool usage:', error);
    // Don't throw - this is non-critical
  }
};

/**
 * Fetch available LLM models
 * @returns {Promise<{models: Array, default: string}>}
 */
export const fetchModels = async () => apiRequest('/api/models', { fallback: 'Failed to load models' });

/**
 * Set the LLM model for a chat (live swap when session is active)
 * @param {string} userId
 * @param {string} chatId
 * @param {string} model
 * @returns {Promise<Object>}
 */
export const updateChatModel = async (userId, chatId, model) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/model`, {
    method: 'PUT',
    body: { model },
    fallback: 'Failed to update chat model',
  });

/**
 * Turn "learn from this chat" on or off.
 * @returns {Promise<{chat_id: string, learning_enabled: boolean}>}
 */
export const setChatLearning = async (userId, chatId, enabled) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/learning`, {
    method: 'PATCH',
    body: { enabled },
    fallback: 'Failed to update learning for this chat',
  });

/**
 * Name who is talking in this chat when it is not the account owner (`null`/empty clears it).
 * @returns {Promise<{chat_id: string, speaker: string|null}>}
 */
export const setChatSpeaker = async (userId, chatId, speaker) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/speaker`, {
    method: 'PATCH',
    body: { speaker: speaker || null },
    fallback: 'Failed to update who is talking in this chat',
  });

/**
 * Mark a chat read (`unread` false: last_read_at = now) or unread again (`unread` true).
 * @returns {Promise<{chat_id: string, read: boolean}>}
 */
export const setChatRead = async (userId, chatId, unread = false) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/chats/${encodeURIComponent(chatId)}/read`, {
    method: unread ? 'DELETE' : 'POST',
    fallback: 'Failed to update the read state of this chat',
  });

/**
 * List system + personal MCP servers for the user
 * @param {string} userId
 * @returns {Promise<{system: Array, extra: Array}>}
 */
export const fetchUserMcpServers = async (userId) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/servers`, { fallback: 'Failed to load MCP servers' });

/**
 * Create a personal remote MCP server
 */
export const createUserMcpServer = async (userId, payload) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/servers`, {
    method: 'POST',
    body: payload,
    fallback: 'Failed to add MCP server',
  });

/**
 * Update a personal remote MCP server
 */
export const updateUserMcpServer = async (userId, serverName, payload) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/servers/${encodeURIComponent(serverName)}`, {
    method: 'PUT',
    body: payload,
    fallback: 'Failed to update MCP server',
  });

/**
 * Delete a personal remote MCP server
 */
export const deleteUserMcpServer = async (userId, serverName) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/servers/${encodeURIComponent(serverName)}`, {
    method: 'DELETE',
    fallback: 'Failed to delete MCP server',
  });

/**
 * Reload this user's MCP toolchain
 */
export const reloadUserMcp = async (userId) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/reload`, {
    method: 'POST',
    fallback: 'Failed to reload tools',
  });


/**
 * Pending OAuth authorization (the consent screen).
 * @returns {Promise<{id, client_name, client_id, redirect_host, scopes: Array, expires_at}>} (404 when unknown or expired)
 */
export const fetchOAuthPending = async (requestId) =>
  apiRequest(`/api/oauth/pending/${encodeURIComponent(requestId)}`, {
    fallback: 'Failed to load the authorization request',
  });

/** Approve with the ticked scope names. Resolves with `{ redirect_url }`. */
export const approveOAuthPending = async (requestId, scopes) =>
  apiRequest(`/api/oauth/pending/${encodeURIComponent(requestId)}/approve`, {
    method: 'POST',
    body: { scopes },
    fallback: 'Could not approve the request',
  });

/** Deny. Resolves with `{ redirect_url }`. */
export const denyOAuthPending = async (requestId) =>
  apiRequest(`/api/oauth/pending/${encodeURIComponent(requestId)}/deny`, {
    method: 'POST',
    fallback: 'Could not deny the request',
  });

/** Connected apps: `{ apps: [{ client_id, client_name, scopes, created_at, last_used_at }] }`. */
export const fetchOAuthApps = async () =>
  apiRequest('/api/oauth/apps', { fallback: 'Failed to load connected apps' });

/** Disconnect an app: revokes its access. */
export const deleteOAuthApp = async (clientId) =>
  apiRequest(`/api/oauth/apps/${encodeURIComponent(clientId)}`, {
    method: 'DELETE',
    fallback: 'Failed to disconnect the app',
  });

/**
 * Scheduled tasks. Task: { id, name, prompt, schedule: { kind, cron?, run_at?, interval_seconds?, timezone },
 * enabled, model, chat_mode, continue_chat_id, next_run_at, last_run_at, last_status, human_schedule, ... }.
 * Run: { id, task_id, task_name, scheduled_for, started_at, finished_at, status, chat_id, error, trigger }.
 */
const TASKS = '/api/scheduled-tasks';
const taskPath = (id) => `${TASKS}/${encodeURIComponent(id)}`;

export const fetchScheduledTasks = async () =>
  apiRequest(TASKS, { fallback: 'Failed to load scheduled tasks' });

export const createScheduledTask = async (spec) =>
  apiRequest(TASKS, { method: 'POST', body: spec, fallback: 'Could not create the task' });

export const updateScheduledTask = async (id, spec) =>
  apiRequest(taskPath(id), { method: 'PATCH', body: spec, fallback: 'Could not save the task' });

export const deleteScheduledTask = async (id) =>
  apiRequest(taskPath(id), { method: 'DELETE', fallback: 'Could not delete the task' });

/** Resolves with { run_id } (202). */
export const runScheduledTaskNow = async (id) =>
  apiRequest(`${taskPath(id)}/run`, { method: 'POST', fallback: 'Could not start the task' });

export const setScheduledTaskEnabled = async (id, enabled) =>
  apiRequest(`${taskPath(id)}/${enabled ? 'resume' : 'pause'}`, {
    method: 'POST',
    fallback: enabled ? 'Could not resume the task' : 'Could not pause the task',
  });

export const fetchScheduledTaskRuns = async (id, limit = 30) =>
  apiRequest(`${taskPath(id)}/runs?limit=${limit}`, { fallback: 'Failed to load runs' });

/** Cross-task feed of recent runs. */
export const fetchScheduledTaskRunFeed = async (limit = 30) =>
  apiRequest(`/api/scheduled-task-runs?limit=${limit}`, { fallback: 'Failed to load runs' });

/** Resolves with { next_runs: [iso x3], human_schedule }; rejects with an ApiError (400, an invalid schedule) carrying `detail`. */
export const previewSchedule = async (schedule, signal) =>
  apiRequest(`${TASKS}/preview`, {
    method: 'POST',
    body: { schedule },
    signal,
    fallback: 'That schedule is not valid',
  });

/**
 * Brain: the map of what Sparky knows.
 * Graph: { nodes: [{ id, namespace, type, label, summary, weight, evidence, active, updated_at, x, y, z }],
 * links: [{ id, source, target, kind: 'edge'|'similar', relation, weight }], stats, generated_at }.
 * Node detail: { node, neighbors: [...], can_forget } (404 when not visible).
 */
export const fetchBrainGraph = async ({ namespaces = 'domain,persona,self', limit = 1500, include_episodes: episodes = false } = {}) =>
  apiRequest(`/api/brain/graph?namespaces=${encodeURIComponent(namespaces)}&limit=${limit}&include_episodes=${episodes ? 'true' : 'false'}`, {
    fallback: 'Failed to load the brain',
  });

export const fetchBrainNode = async (id, includeEpisodes = false) =>
  apiRequest(`/api/brain/node/${encodeURIComponent(id)}?include_episodes=${includeEpisodes ? 'true' : 'false'}`, {
    fallback: 'Failed to load this memory',
  });

export const deleteBrainNode = async (id) =>
  apiRequest(`/api/brain/node/${encodeURIComponent(id)}`, { method: 'DELETE', fallback: 'Could not forget this' });

/**
 * Outside view: a separate reviewer's observations of the assistant's habits, written without seeing its views.
 * GET -> { run: null | { id, created_at, chat_count, model, observations: [{ statement, kind, chats }],
 * comparison_available, matched: [{ observation, view: { handle, text } }], unseen_by_you: [obs],
 * unobserved: [{ handle, text }] }, min_interval_hours }.
 * POST queues a run: { queued, already }; 429 (ApiError, status 429) inside the rate-limit window.
 */
export const fetchOutsideView = async () =>
  apiRequest('/api/self-model/outside-view', { fallback: 'Failed to load the outside view' });

export const queueOutsideView = async () =>
  apiRequest('/api/self-model/outside-view', { method: 'POST', fallback: 'Could not queue the outside view' });

/** The signed-in account (same payload AuthProvider keeps as `user`). */
export const fetchMe = async () => apiRequest('/api/auth/me', { fallback: 'Failed to load account' });

/** Change the signed-in user's password. */
export const changePassword = async (currentPassword, newPassword) =>
  apiRequest('/api/auth/change-password', {
    method: 'POST',
    body: { current_password: currentPassword, new_password: newPassword },
    fallback: 'Failed to change password',
  });

// ---------------------------------------------------------------------------
// Admin
// ---------------------------------------------------------------------------

const enc = encodeURIComponent;

/** @returns {Promise<{servers: Array, config_path: string}>} */
export const fetchAdminMcpServers = async () =>
  apiRequest('/api/admin/mcp/servers', { fallback: 'Failed to load MCP servers' });

export const createAdminMcpServer = async (payload) =>
  apiRequest('/api/admin/mcp/servers', { method: 'POST', body: payload, fallback: 'Save failed' });

export const updateAdminMcpServer = async (name, payload) =>
  apiRequest(`/api/admin/mcp/servers/${enc(name)}`, { method: 'PUT', body: payload, fallback: 'Save failed' });

export const setAdminMcpServerDisabled = async (name, disabled) =>
  apiRequest(`/api/admin/mcp/servers/${enc(name)}/disabled`, {
    method: 'PATCH',
    body: { disabled },
    fallback: 'Update failed',
  });

export const deleteAdminMcpServer = async (name) =>
  apiRequest(`/api/admin/mcp/servers/${enc(name)}`, { method: 'DELETE', fallback: 'Delete failed' });

export const reloadAdminMcpServers = async () =>
  apiRequest('/api/admin/mcp/reload', { method: 'POST', fallback: 'Reload failed' });

/** Reload one server. The endpoint answers 200 with `{success, message}`. */
export const reloadAdminServer = async (name) =>
  apiRequest(`/api/admin/servers/${enc(name)}/reload`, { method: 'POST', fallback: 'Reload failed' });

export const fetchAdminToolCache = async () =>
  apiRequest('/api/admin/tool_cache_status', { fallback: 'Failed to load cache status' });

export const fetchAdminEnv = async () => apiRequest('/api/admin/env', { fallback: 'Failed to load environment variables' });

/** Update one variable. The endpoint answers `{success, message}`; a refusal is thrown as an Error. */
export const updateAdminEnvVar = async (key, value) => {
  const data = await apiRequest(`/api/admin/env/${enc(key)}`, {
    method: 'PUT',
    body: { value },
    fallback: 'Failed to update variable',
  });
  if (data && data.success === false) {
    throw new ApiError(data.message || data.detail || 'Unknown error', 200, data.message || data.detail);
  }
  return data;
};

export const fetchAdminSystem = async () => apiRequest('/api/admin/system', { fallback: 'Failed to load system info' });

export const fetchAdminUsers = async () => apiRequest('/api/admin/users', { fallback: 'Failed to load users' });

export const createAdminUser = async (body) =>
  apiRequest('/api/admin/users', { method: 'POST', body, fallback: 'Failed to save user' });

export const updateAdminUser = async (userId, body) =>
  apiRequest(`/api/admin/users/${enc(userId)}`, { method: 'PUT', body, fallback: 'Failed to save user' });

export const deleteAdminUser = async (userId) =>
  apiRequest(`/api/admin/users/${enc(userId)}`, { method: 'DELETE', fallback: 'Failed to delete user' });

export const assignAdminRole = async (userId, role) =>
  apiRequest(`/api/admin/users/${enc(userId)}/roles`, { method: 'POST', body: { role }, fallback: 'Failed to assign role' });

export const removeAdminRole = async (userId, role) =>
  apiRequest(`/api/admin/users/${enc(userId)}/roles/${enc(role)}`, { method: 'DELETE', fallback: 'Failed to remove role' });

/**
 * Grounding record (written by the runtime from string matching): GET ?days= -> { days, turns,
 * turns_with_identifiers, identifiers, classes: { tool, user, earlier, prompt, none }, none_rate,
 * without_tool_calls / with_tool_calls: { turns, identifiers, none, none_rate },
 * recent_none: [{ text, kind, date, chat }], explanation }.
 */
export const fetchGrounding = async (days = 7) =>
  apiRequest(`/api/self-model/grounding?days=${encodeURIComponent(days)}`, { fallback: 'Failed to load the grounding record' });
