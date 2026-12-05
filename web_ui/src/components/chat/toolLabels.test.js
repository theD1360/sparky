import { toolLabel } from './toolLabels';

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
