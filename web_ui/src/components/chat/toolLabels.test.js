import { toolLabel, usedSkill } from './toolLabels';

describe('usedSkill', () => {
  test('reading the SKILL.md of a skill is using the skill', () => {
    expect(usedSkill('read_file', { file_path: '/skills/built-in/deep-dive/SKILL.md' })).toEqual({
      name: 'deep-dive',
      source: 'built-in',
      pinned: false,
    });
    expect(usedSkill('read_file', { file_path: '/skills/user/my-skill/SKILL.md' }).source).toBe('user');
    expect(usedSkill('read_file', { file_path: '/skills/server/x1/SKILL.md' }).name).toBe('x1');
  });

  test('a skill pinned with a slash command is a use_skill step', () => {
    expect(usedSkill('use_skill', { name: 'pdf-forms', pinned: true })).toEqual({ name: 'pdf-forms', source: null, pinned: true });
  });

  test('other reads and tools are not skill use', () => {
    expect(usedSkill('read_file', { file_path: '/skills/user/my-skill/reference.md' })).toBeNull();
    expect(usedSkill('read_file', { file_path: '/notes/skills/user/x/SKILL.md' })).toBeNull();
    expect(usedSkill('read_file', { file_path: '/skills/user/../etc/SKILL.md' })).toBeNull();
    expect(usedSkill('write_file', { file_path: '/skills/user/my-skill/SKILL.md' })).toBeNull();
    expect(usedSkill('use_skill', {})).toBeNull();
    expect(usedSkill('read_file', undefined)).toBeNull();
  });
});

describe('toolLabel', () => {
  test('new and old names share a label', () => {
    expect(toolLabel('fetch')).toBe('Fetch a web page');
    expect(toolLabel('fetch_fetch')).toBe('Fetch a web page');
    expect(toolLabel('git_status')).toBe('Git status');
    expect(toolLabel('git_git_status')).toBe('Git status');
    expect(toolLabel('duckduckgo_search')).toBe('Search the web');
    expect(toolLabel('time_get_current_time')).toBe('Current time');
  });
  test('unknown names, stock tools and non-strings are untouched', () => {
    expect(toolLabel('read_file')).toBe('read_file');
    expect(toolLabel('usr_fetch')).toBe('usr_fetch');
    expect(toolLabel('git_git_rebase')).toBe('git_git_rebase');
    expect(toolLabel(undefined)).toBeUndefined();
  });
});
