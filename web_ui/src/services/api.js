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
  constructor(message, status, detail, data) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail || null;
    this.data = data || null; // the parsed error body, e.g. { detail, candidates } when a URL holds several skills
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
 * @param {{method?: string, body?: any, form?: FormData, fallback?: string, signal?: AbortSignal}} [options]
 */
export const apiRequest = async (path, { method = 'GET', body, form, fallback, signal } = {}) => {
  const headers = { ...getAuthHeaders() };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(apiUrl(path), {
    method,
    headers,
    // `form` is a FormData: the browser sets the multipart Content-Type (with its boundary) itself.
    ...(form !== undefined ? { body: form } : body !== undefined ? { body: JSON.stringify(body) } : {}),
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
    throw new ApiError(detail || fallback || `Request failed (${response.status})`, response.status, detail, data);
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
 * @returns {Promise<{system: Array, extra: Array, builtin_tools?: Array}>} servers carry status, error and tools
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
 * Try an MCP server definition without saving it.
 * Pass `server_name` when editing so the saved token is reused.
 * @returns {Promise<{ok: boolean, tools: Array<{name: string, description: string}>, error: string|null}>}
 */
export const testUserMcpServer = async (userId, payload) =>
  apiRequest(`/api/user/${encodeURIComponent(userId)}/mcp/test`, {
    method: 'POST',
    body: payload,
    fallback: 'Failed to test the connection',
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

/** Connected apps: `{ apps: [{ client_id, client_name, scopes, created_at, last_used_at, can_teach }] }`. */
export const fetchOAuthApps = async () =>
  apiRequest('/api/oauth/apps', { fallback: 'Failed to load connected apps' });

/** Let (or stop letting) an app's chats teach Sparky. Resolves with the updated app. */
export const updateOAuthApp = async (clientId, { can_teach }) =>
  apiRequest(`/api/oauth/apps/${encodeURIComponent(clientId)}`, {
    method: 'PATCH',
    body: { can_teach },
    fallback: 'Could not change the app',
  });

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
const DOCUMENTS = '/api/documents';

/** The caller's private documents: a bare array of { id, filename, chunks, chars, uploaded_at }. */
export const fetchDocuments = async () => apiRequest(DOCUMENTS, { fallback: 'Failed to load documents' });

/** One document: the list item plus `passages: [{ index, passage, heading, text }]` sorted by index. 404 when it is not the caller's. */
export const fetchDocument = async (id) =>
  apiRequest(`${DOCUMENTS}/${encodeURIComponent(id)}`, { fallback: 'Failed to load the document' });

/** Resolves with { id, filename, status: 'created' | 'unchanged', chunks }. A rejection carries the server's `detail`. */
export const uploadDocument = async (file, collectionId = null) => {
  const form = new FormData();
  form.append('file', file);
  if (collectionId) form.append('collection_id', collectionId);
  return apiRequest(DOCUMENTS, { method: 'POST', form, fallback: 'Upload failed' });
};

/** Ranked passages: [{ doc_id, filename, chunk_index, passage, heading, text, similarity, score }]. 422/503 carry `detail`. */
export const searchDocuments = async (q, { k = 10, mode = 'hybrid', collectionId, includeGenerated = false } = {}) =>
  apiRequest(`${DOCUMENTS}/search?q=${encodeURIComponent(q)}&k=${k}&mode=${encodeURIComponent(mode)}${collectionId ? `&collection_id=${encodeURIComponent(collectionId)}` : ''}&include_generated=${includeGenerated ? 'true' : 'false'}`, {
    fallback: 'Search failed',
  });

/**
 * Collections: [{ id, name, documents, created_at, team_id, team_name }], your own first, then those of your
 * teams (team_id / team_name set). Unsorted (collection_id null) is not a collection.
 */
export const fetchDocumentCollections = async () =>
  apiRequest(`${DOCUMENTS}/collections`, { fallback: 'Failed to load collections' });

/** `teamId` creates the collection for that team (needs team.documents.write there); omitted = your own. */
export const createDocumentCollection = async (name, teamId = null) =>
  apiRequest(`${DOCUMENTS}/collections`, {
    method: 'POST',
    body: teamId ? { name, team_id: teamId } : { name },
    fallback: 'Could not create the collection',
  });

export const renameDocumentCollection = async (id, name) =>
  apiRequest(`${DOCUMENTS}/collections/${encodeURIComponent(id)}`, { method: 'PATCH', body: { name }, fallback: 'Could not rename the collection' });

/** Resolves with { deleted, id, moved } (its documents become Unsorted); a team's collection is deleted WITH its documents ({ documents_deleted }). */
export const deleteDocumentCollection = async (id) =>
  apiRequest(`${DOCUMENTS}/collections/${encodeURIComponent(id)}`, { method: 'DELETE', fallback: 'Could not delete the collection' });

/** Move a document into a collection (null = Unsorted). Resolves with the updated item. */
export const moveDocument = async (id, collectionId) =>
  apiRequest(`${DOCUMENTS}/${encodeURIComponent(id)}`, { method: 'PATCH', body: { collection_id: collectionId || null }, fallback: 'Could not move the document' });

/**
 * The original file as a Blob. Auth is a bearer header (not a cookie), so a plain link cannot fetch it:
 * the bytes are fetched here and the caller turns them into an object URL.
 */
export const fetchDocumentFile = async (id) => {
  const response = await fetch(apiUrl(`${DOCUMENTS}/${encodeURIComponent(id)}/file`), { headers: getAuthHeaders() });
  if (!response.ok) {
    let detail = null;
    try {
      detail = errorMessage(await response.json(), null);
    } catch (error) {
      detail = null;
    }
    throw new ApiError(detail || `Download failed (${response.status})`, response.status, detail);
  }
  return response.blob();
};

/** Mark a document Sparky wrote as reviewed (or not). 422 when it was uploaded. Resolves with the updated item. */
export const reviewDocument = async (id, reviewed) =>
  apiRequest(`${DOCUMENTS}/${encodeURIComponent(id)}/review`, { method: 'POST', body: { reviewed: Boolean(reviewed) }, fallback: 'Could not update the document' });

/**
 * Chat attachment upload: the file becomes a document tied to the chat. Resolves with
 * { id, filename, status, chunks, kind: 'text' | 'image', bytes, description }; `description` is model-written
 * for images (it may be wrong) or null. A rejection carries the server's `detail`.
 */
export const uploadChatAttachment = async (chatId, file) => {
  const form = new FormData();
  form.append('file', file);
  return apiRequest(`/api/chats/${encodeURIComponent(chatId)}/attachments`, { method: 'POST', form, fallback: 'Upload failed' });
};

/** The image thumbnail of an attachment as a Blob (bearer header, so not usable as a plain <img src>). */
export const fetchFileThumbnail = async (fileId) => {
  const response = await fetch(apiUrl(`/file_thumbnail/${fileId}`), { headers: getAuthHeaders() });
  if (!response.ok) throw new ApiError(`Thumbnail failed (${response.status})`, response.status, null);
  return response.blob();
};

/** Keep (or stop keeping) a chat attachment in the library. `collectionId` undefined leaves its collection alone, null = Unsorted. */
export const keepDocument = async (id, kept, collectionId) =>
  apiRequest(`${DOCUMENTS}/${encodeURIComponent(id)}/keep`, {
    method: 'POST',
    body: { kept: Boolean(kept), ...(collectionId !== undefined ? { collection_id: collectionId } : {}) },
    fallback: 'Could not update the document',
  });

export const deleteDocument = async (id) =>
  apiRequest(`${DOCUMENTS}/${encodeURIComponent(id)}`, { method: 'DELETE', fallback: 'Could not delete the document' });

const SKILLS = '/api/skills';

/**
 * The caller's skills: a bare array of { name, description, source: 'built-in' | 'server' | 'user', enabled,
 * in_prompt, overridden_by, refused, files, bytes } (own skills also carry origin, source_ref, allow_unattended,
 * version, updated_at).
 */
export const fetchSkills = async () => apiRequest(SKILLS, { fallback: 'Failed to load skills' });

/** One skill: the list item plus `skill_md` (text) and `file_list: [{ path, size }]`. */
export const fetchSkill = async (source, name, teamId = null) =>
  apiRequest(`${SKILLS}/${encodeURIComponent(source)}/${encodeURIComponent(name)}${teamId ? `?team_id=${encodeURIComponent(teamId)}` : ''}`, {
    fallback: 'Failed to load the skill',
  });

function skillRequest(input, fallback) {
  if (input && input.file) {
    const form = new FormData();
    form.append('file', input.file);
    return { method: 'POST', form, fallback };
  }
  return { method: 'POST', body: input, fallback };
}

/**
 * A preview, nothing is saved. `input` is { file } (a .zip, .skill or SKILL.md), { url, path? } (a GitHub
 * repository or folder, or a direct .zip / .skill link) or the editor's fields { name, description, body }.
 * Resolves with { name, description, skill_md, files, warnings, source, source_ref, total_bytes, replaces,
 * exists, pinned_url }; a rejection carries the reason in `detail`, and `data.candidates` (folders to
 * choose from, send one back as `path`) when a URL holds several skills.
 */
export const previewSkill = async (input) => apiRequest(`${SKILLS}/import`, skillRequest(input, 'Could not read the skill'));

/** Saves a reviewed skill, DISABLED. Same `input` as previewSkill. Resolves with the list item. */
export const saveSkill = async (input) => apiRequest(SKILLS, skillRequest(input, 'Could not save the skill'));

/**
 * Edit one of your skills: { skill_md } (the whole file) or { description, body }, plus optional files; or
 * { url, expect_ref? } to update it from where it came from (it is switched off again for a new review).
 */
export const updateSkill = async (name, body) =>
  apiRequest(`${SKILLS}/user/${encodeURIComponent(name)}`, { method: 'PUT', body, fallback: 'Could not save the skill' });

/** `flags`: { enabled?, allow_unattended? }. */
export const patchSkill = async (source, name, flags) =>
  apiRequest(`${SKILLS}/${encodeURIComponent(source)}/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    body: flags,
    fallback: 'Could not change the skill',
  });

export const deleteSkill = async (name) =>
  apiRequest(`${SKILLS}/user/${encodeURIComponent(name)}`, { method: 'DELETE', fallback: 'Could not delete the skill' });

const ADMIN_SKILLS = '/api/admin/skills';

/** Admin: every built-in and server skill, `enabled` = the setting for everyone. */
export const fetchAdminSkills = async () => apiRequest(ADMIN_SKILLS, { fallback: 'Failed to load skills' });

export const fetchAdminSkill = async (source, name) =>
  apiRequest(`${ADMIN_SKILLS}/${encodeURIComponent(source)}/${encodeURIComponent(name)}`, { fallback: 'Failed to load the skill' });

/** Preview (nothing saved) of a server skill; `input` as for previewSkill. */
export const previewAdminSkill = async (input) =>
  apiRequest(`${ADMIN_SKILLS}/import`, skillRequest(input, 'Could not read the skill'));

/** Saves a reviewed server skill (it is on for everyone at once). */
export const saveAdminSkill = async (input) => apiRequest(ADMIN_SKILLS, skillRequest(input, 'Could not save the skill'));

export const updateAdminSkill = async (name, body) =>
  apiRequest(`${ADMIN_SKILLS}/server/${encodeURIComponent(name)}`, { method: 'PUT', body, fallback: 'Could not save the skill' });

/** Turn a built-in or server skill on or off for everyone. */
export const setAdminSkillEnabled = async (source, name, enabled) =>
  apiRequest(`${ADMIN_SKILLS}/${encodeURIComponent(source)}/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    body: { enabled },
    fallback: 'Could not change the skill',
  });

export const deleteAdminSkill = async (name) =>
  apiRequest(`${ADMIN_SKILLS}/server/${encodeURIComponent(name)}`, { method: 'DELETE', fallback: 'Could not delete the skill' });

const PLANS = '/api/plans';

/**
 * Plans (documents of kind "plan"). A plan: { id, name, title, goal, status: 'draft' | 'approved' | 'in_progress' | 'done' |
 * 'abandoned', reviewed, steps: [{ id, text, status: 'pending' | 'in_progress' | 'completed' | 'skipped', note, updated_at }],
 * step_counts, active_chat_id }. `fetchPlan` adds `text` (markdown) and `chats`. 404 when it is not the caller's.
 */
export const fetchPlan = async (id) => apiRequest(`${PLANS}/${encodeURIComponent(id)}`, { fallback: 'Failed to load the plan' });

/**
 * Versions. `fetchPlan` of any version id answers with that version (`is_latest`, `latest_id`, `version`, `version_count`,
 * `plan_id`, `author`, `note`, and `proposal`: a change Sparky proposed that waits for approval, or null); a proposed
 * change has `proposed_for` (the version it would replace). It also returns `approach`, `risks` and `success_criteria`.
 */
export const fetchPlanVersions = async (id) =>
  apiRequest(`${PLANS}/${encodeURIComponent(id)}/versions`, { fallback: 'Failed to load the versions' });

/**
 * Edit a plan (its latest version): `body` is { steps: [{ id?, text }], title?, goal?, approach?, risks?,
 * success_criteria?, note? }. Makes a new version and resolves with it (a new id).
 */
export const updatePlan = async (id, body) =>
  apiRequest(`${PLANS}/${encodeURIComponent(id)}`, { method: 'PUT', body, fallback: 'Could not save the plan' });

/** The plan a chat is running now (an array of zero or one plan). */
export const fetchChatPlans = async (chatId) =>
  apiRequest(`${PLANS}?chat_id=${encodeURIComponent(chatId)}`, { fallback: 'Failed to load the plan' });

/** draft -> approved (the plan becomes a source for Sparky's searches). Resolves with the plan. */
export const approvePlan = async (id) =>
  apiRequest(`${PLANS}/${encodeURIComponent(id)}/approve`, { method: 'POST', fallback: 'Could not approve the plan' });

/** Stop a plan (any status but done). Resolves with the plan. */
export const abandonPlan = async (id) =>
  apiRequest(`${PLANS}/${encodeURIComponent(id)}/abandon`, { method: 'POST', fallback: 'Could not abandon the plan' });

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
export const fetchBrainGraph = async ({ namespaces = 'domain,persona,self', limit = 1500, include_episodes: episodes = false, include_documents: documents = false } = {}) =>
  apiRequest(`/api/brain/graph?namespaces=${encodeURIComponent(namespaces)}&limit=${limit}&include_episodes=${episodes ? 'true' : 'false'}&include_documents=${documents ? 'true' : 'false'}`, {
    fallback: 'Failed to load the brain',
  });

export const fetchBrainNode = async (id, includeEpisodes = false, includeDocuments = false) =>
  apiRequest(`/api/brain/node/${encodeURIComponent(id)}?include_episodes=${includeEpisodes ? 'true' : 'false'}&include_documents=${includeDocuments ? 'true' : 'false'}`, {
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

/** Replace a user's site roles in one transaction. */
export const setAdminUserRoles = async (userId, roles) =>
  apiRequest(`/api/admin/users/${enc(userId)}/roles`, { method: 'PUT', body: { roles }, fallback: 'Failed to save roles' });

export const removeAdminRole = async (userId, role) =>
  apiRequest(`/api/admin/users/${enc(userId)}/roles/${enc(role)}`, { method: 'DELETE', fallback: 'Failed to remove role' });

/** Roles and permissions (needs roles.manage). `scope` is 'site' or 'team'. */
export const fetchAdminPermissions = async () =>
  apiRequest('/api/admin/permissions', { fallback: 'Failed to load permissions' });

export const fetchAdminRoles = async () => apiRequest('/api/admin/roles', { fallback: 'Failed to load roles' });

export const createAdminRole = async (body) =>
  apiRequest('/api/admin/roles', { method: 'POST', body, fallback: 'Failed to create role' });

export const updateAdminRole = async (roleId, body) =>
  apiRequest(`/api/admin/roles/${enc(roleId)}`, { method: 'PATCH', body, fallback: 'Failed to save role' });

export const deleteAdminRole = async (roleId) =>
  apiRequest(`/api/admin/roles/${enc(roleId)}`, { method: 'DELETE', fallback: 'Failed to delete role' });

/**
 * Grounding record (written by the runtime from string matching): GET ?days= -> { days, turns,
 * turns_with_identifiers, identifiers, classes: { tool, user, earlier, prompt, none }, none_rate,
 * without_tool_calls / with_tool_calls: { turns, identifiers, none, none_rate },
 * recent_none: [{ text, kind, date, chat }], explanation }.
 */
export const fetchGrounding = async (days = 7) =>
  apiRequest(`/api/self-model/grounding?days=${encodeURIComponent(days)}`, { fallback: 'Failed to load the grounding record' });

/** Teams (the signed-in user's own), members and team invites. */
const TEAMS = '/api/teams';
const teamPath = (id) => `${TEAMS}/${enc(id)}`;

export const fetchMyTeams = async () => apiRequest(TEAMS, { fallback: 'Failed to load teams' });

/** Team-scope roles, for pickers (any signed-in user). */
export const fetchTeamRoles = async () => apiRequest(`${TEAMS}/roles`, { fallback: 'Failed to load team roles' });

export const createTeam = async (body) => apiRequest(TEAMS, { method: 'POST', body, fallback: 'Failed to create team' });

export const fetchTeam = async (id) => apiRequest(teamPath(id), { fallback: 'Failed to load team' });

export const updateTeam = async (id, body) =>
  apiRequest(teamPath(id), { method: 'PATCH', body, fallback: 'Failed to save team' });

export const deleteTeam = async (id) => apiRequest(teamPath(id), { method: 'DELETE', fallback: 'Failed to delete team' });

export const fetchTeamMembers = async (id) =>
  apiRequest(`${teamPath(id)}/members`, { fallback: 'Failed to load members' });

/** `body`: { user (username or email), role_id }. */
export const addTeamMember = async (id, body) =>
  apiRequest(`${teamPath(id)}/members`, { method: 'POST', body, fallback: 'Failed to add member' });

export const changeTeamMemberRole = async (id, userId, roleId) =>
  apiRequest(`${teamPath(id)}/members/${enc(userId)}`, {
    method: 'PATCH',
    body: { role_id: roleId },
    fallback: 'Failed to change role',
  });

/** Remove a member, or leave the team when `userId` is yourself. */
export const removeTeamMember = async (id, userId) =>
  apiRequest(`${teamPath(id)}/members/${enc(userId)}`, { method: 'DELETE', fallback: 'Failed to remove member' });

export const fetchTeamInvites = async (id) =>
  apiRequest(`${teamPath(id)}/invites`, { fallback: 'Failed to load invitations' });

/** `body`: { team_role_id?, expires_in_days?, max_uses?, note? }. Resolves with the invite plus its one-time `token` and `link`. */
export const createTeamInvite = async (id, body) =>
  apiRequest(`${teamPath(id)}/invites`, { method: 'POST', body, fallback: 'Failed to create invitation' });

export const revokeTeamInvite = async (id, inviteId) =>
  apiRequest(`${teamPath(id)}/invites/${enc(inviteId)}`, { method: 'DELETE', fallback: 'Failed to revoke invitation' });

/** What a team shares: { collections, documents, skills, mcp_servers } counts (what deleting the team removes). */
export const fetchTeamSharing = async (id) => apiRequest(`${teamPath(id)}/sharing`, { fallback: 'Failed to load the team' });

/** The team's document collections: [{ id, name, documents, team_id, team_name }]. */
export const fetchTeamCollections = async (id) =>
  apiRequest(`${teamPath(id)}/collections`, { fallback: 'Failed to load the team documents' });

/** Team skills (any member reads; team.skills.manage changes them). Same shapes as the personal /api/skills. */
export const fetchTeamSkills = async (id) => apiRequest(`${teamPath(id)}/skills`, { fallback: 'Failed to load the team skills' });

export const fetchTeamSkill = async (id, name) =>
  apiRequest(`${teamPath(id)}/skills/${enc(name)}`, { fallback: 'Failed to load the skill' });

export const previewTeamSkill = async (id, input) =>
  apiRequest(`${teamPath(id)}/skills/import`, skillRequest(input, 'Could not read the skill'));

/** Saves a reviewed skill for the team, switched off. */
export const saveTeamSkill = async (id, input) =>
  apiRequest(`${teamPath(id)}/skills`, skillRequest(input, 'Could not save the skill'));

export const updateTeamSkill = async (id, name, body) =>
  apiRequest(`${teamPath(id)}/skills/${enc(name)}`, { method: 'PUT', body, fallback: 'Could not save the skill' });

/** `flags`: { enabled?, allow_unattended? }. */
export const patchTeamSkill = async (id, name, flags) =>
  apiRequest(`${teamPath(id)}/skills/${enc(name)}`, { method: 'PATCH', body: flags, fallback: 'Could not change the skill' });

export const deleteTeamSkill = async (id, name) =>
  apiRequest(`${teamPath(id)}/skills/${enc(name)}`, { method: 'DELETE', fallback: 'Could not delete the skill' });

/**
 * Team MCP servers: { servers: [{ name, url, description, has_bearer_token, bearerToken: '***', headers: { k: '***' } }] }.
 * Secrets are write-only: the server never returns them. On an update, send '***' back to keep a stored value.
 */
export const fetchTeamMcpServers = async (id) =>
  apiRequest(`${teamPath(id)}/mcp/servers`, { fallback: 'Failed to load the team MCP servers' });

export const createTeamMcpServer = async (id, body) =>
  apiRequest(`${teamPath(id)}/mcp/servers`, { method: 'POST', body, fallback: 'Failed to add the MCP server' });

export const updateTeamMcpServer = async (id, name, body) =>
  apiRequest(`${teamPath(id)}/mcp/servers/${enc(name)}`, { method: 'PUT', body, fallback: 'Failed to save the MCP server' });

export const deleteTeamMcpServer = async (id, name) =>
  apiRequest(`${teamPath(id)}/mcp/servers/${enc(name)}`, { method: 'DELETE', fallback: 'Failed to remove the MCP server' });

/** Team knowledge: notes a team shares with its members. Members read; team.knowledge.write changes them. Non-members get a 404. */
export const fetchTeamKnowledge = async (id, q = '') =>
  apiRequest(`${teamPath(id)}/knowledge${q ? `?q=${enc(q)}` : ''}`, { fallback: 'Failed to load the team knowledge' });

export const createTeamNote = async (id, body) =>
  apiRequest(`${teamPath(id)}/knowledge`, { method: 'POST', body, fallback: 'Failed to save the note' });

export const updateTeamNote = async (id, noteId, body) =>
  apiRequest(`${teamPath(id)}/knowledge/${enc(noteId)}`, { method: 'PUT', body, fallback: 'Failed to save the note' });

export const deleteTeamNote = async (id, noteId) =>
  apiRequest(`${teamPath(id)}/knowledge/${enc(noteId)}`, { method: 'DELETE', fallback: 'Failed to delete the note' });

/** Admin: every team, server settings and site invitations. */
export const fetchAdminTeams = async () => apiRequest('/api/admin/teams', { fallback: 'Failed to load teams' });

export const fetchAdminInvites = async () => apiRequest('/api/admin/invites', { fallback: 'Failed to load invitations' });

/** `body`: { team_id?, team_role_id?, site_role?, expires_in_days?, max_uses?, note? }. */
export const createAdminInvite = async (body) =>
  apiRequest('/api/admin/invites', { method: 'POST', body, fallback: 'Failed to create invitation' });

export const revokeAdminInvite = async (inviteId) =>
  apiRequest(`/api/admin/invites/${enc(inviteId)}`, { method: 'DELETE', fallback: 'Failed to revoke invitation' });

/** { registration_mode: 'open' | 'invite', team_creation: 'everyone' | 'admins', audit_retention_days: number } */
export const fetchAdminSettings = async () => apiRequest('/api/admin/settings', { fallback: 'Failed to load settings' });

export const updateAdminSettings = async (body) =>
  apiRequest('/api/admin/settings', { method: 'PUT', body, fallback: 'Failed to save settings' });

/** Public: { status, team_name, invited_by }. */
export const fetchInvitePreview = async (token) =>
  apiRequest(`/api/invites/${enc(token)}`, { fallback: 'Failed to load the invitation' });

export const acceptInvite = async (token) =>
  apiRequest(`/api/invites/${enc(token)}/accept`, { method: 'POST', fallback: 'Failed to accept the invitation' });

/** Public: { mode: 'open' | 'invite', first_user }. */
export const fetchRegistration = async () =>
  apiRequest('/api/auth/registration', { fallback: 'Failed to load sign-up settings' });

/** Audit log. Filters are query params; paging is keyset: pass the previous page's `next_cursor` as `before`. */
const queryString = (params) => {
  const q = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  });
  const text = q.toString();
  return text ? `?${text}` : '';
};

/** Admin & team activity (audit.view): { events: [{ id, at, actor_id, actor_name, action, target_type, target_id, target_name, team_id, details, ip }], next_cursor }. */
export const fetchAdminAudit = async (params) =>
  apiRequest(`/api/admin/audit${queryString(params)}`, { fallback: 'Failed to load the audit log' });

/** Calls MCP clients made (audit.view): { calls: [{ id, at, user_id, user_name, client_id, tool, scope, args, ok, error, chat_id, duration_ms }], next_cursor }. */
export const fetchAdminMcpAudit = async (params) =>
  apiRequest(`/api/admin/audit/mcp${queryString(params)}`, { fallback: 'Failed to load the MCP calls' });

/** One team's activity (team.settings.manage): same shape as the admin events. */
export const fetchTeamAudit = async (id, params) =>
  apiRequest(`${teamPath(id)}/audit${queryString(params)}`, { fallback: 'Failed to load the team activity' });

/** The filtered admin view as a CSV Blob (the bearer header rules out a plain download link). */
export const exportAdminAudit = async (params) => {
  const response = await fetch(apiUrl(`/api/admin/audit/export${queryString(params)}`), { headers: getAuthHeaders() });
  if (!response.ok) {
    let detail = null;
    try {
      detail = errorMessage(await response.json(), null);
    } catch (error) {
      detail = null;
    }
    throw new ApiError(detail || `Export failed (${response.status})`, response.status, detail);
  }
  return response.blob();
};
