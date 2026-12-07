/**
 * Human-friendly labels for built-in tools. Old chats keep the names tools had before they were
 * shortened (`fetch_fetch`, `git_git_status`, ...), so those map to the same labels. Unknown names
 * (user-added servers, new tools) are shown as they are.
 */
const LABELS = {
  fetch: 'Fetch a web page',
  web_search: 'Search the web',
  get_current_time: 'Current time',
  convert_time: 'Convert time zones',
  get_time_ago: 'Time since',
  save_workflow: 'Save workflow',
  list_workflows: 'List workflows',
  get_workflow: 'Get workflow',
  delete_workflow: 'Delete workflow',
  git_status: 'Git status',
  git_diff: 'Git diff',
  git_diff_staged: 'Git diff (staged)',
  git_diff_unstaged: 'Git diff (unstaged)',
  git_log: 'Git log',
  git_show: 'Git show',
  git_add: 'Git add',
  git_commit: 'Git commit',
  git_reset: 'Git reset',
  git_checkout: 'Git checkout',
  git_create_branch: 'Git create branch',
  git_branch: 'Git branches',
  git_remote: 'Git remotes',
  use_skill: 'Use a skill',
};

// Names used before the rename: server-prefixed.
const LEGACY = {
  fetch_fetch: 'fetch',
  duckduckgo_search: 'web_search',
  time_get_current_time: 'get_current_time',
  time_convert_time: 'convert_time',
  time_get_time_ago: 'get_time_ago',
  knowledge_save_workflow: 'save_workflow',
  knowledge_list_workflows: 'list_workflows',
  knowledge_get_workflow: 'get_workflow',
  knowledge_delete_workflow: 'delete_workflow',
};

export function toolLabel(name) {
  if (typeof name !== 'string' || !name) return name;
  const key = LEGACY[name] || name.replace(/^git_git_/, 'git_');
  return LABELS[key] || name;
}

const SKILL_FILE = /^\/skills\/(built-in|server|user)\/([a-z0-9][a-z0-9-]*)\/SKILL\.md$/;

/**
 * The skill a tool step used, or null. A skill is used when the agent reads its SKILL.md
 * (`read_file /skills/<source>/<name>/SKILL.md`) or when the user pinned it with `/name` (a `use_skill` step).
 * Returns { name, source, pinned }; `source` is null for a pinned skill.
 */
export function usedSkill(toolName, args) {
  if (toolName === 'use_skill' && args && typeof args.name === 'string' && args.name) {
    return { name: args.name, source: null, pinned: true };
  }
  if (toolName === 'read_file' && args && typeof args.file_path === 'string') {
    const match = SKILL_FILE.exec(args.file_path);
    if (match) return { name: match[2], source: match[1], pinned: false };
  }
  return null;
}
