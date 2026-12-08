import { splitSkillMd, formatBytes, originLabel, splitSourceRef, skillNote, buildSlashItems } from './skills';

describe('splitSkillMd', () => {
  test('separates the frontmatter from the body', () => {
    const { front, body } = splitSkillMd('---\nname: a\ndescription: b\n---\n\n# Title\ntext');
    expect(front).toBe('name: a\ndescription: b');
    expect(body).toBe('\n# Title\ntext');
  });

  test('a file without frontmatter is all body', () => {
    expect(splitSkillMd('# Just text')).toEqual({ front: '', body: '# Just text' });
    expect(splitSkillMd(undefined)).toEqual({ front: '', body: '' });
  });

  test('handles CRLF line endings', () => {
    const { front, body } = splitSkillMd('---\r\nname: a\r\n---\r\nbody');
    expect(front).toBe('name: a');
    expect(body).toBe('body');
  });
});

test('formatBytes', () => {
  expect(formatBytes(0)).toBe('0 B');
  expect(formatBytes(512)).toBe('512 B');
  expect(formatBytes(1536)).toBe('1.5 KB');
  expect(formatBytes(20 * 1024)).toBe('20 KB');
  expect(formatBytes(3 * 1024 * 1024)).toBe('3.0 MB');
});

test('originLabel names where a skill came from', () => {
  expect(originLabel({ source: 'built-in' })).toBe('Built-in');
  expect(originLabel({ source: 'server' })).toBe('Server');
  expect(originLabel({ source: 'user', origin: 'upload', source_ref: 'x.zip' })).toBe('Uploaded from x.zip');
  expect(originLabel({ source: 'user', origin: 'editor' })).toBe('Written here');
  expect(originLabel({ source: 'user', origin: 'sparky' })).toBe('Drafted by Sparky');
  expect(originLabel({ source: 'user', origin: 'sparky', source_ref: 'c1' }, { c1: 'Release notes' })).toBe('Drafted by Sparky in Release notes');
  expect(originLabel({ source: 'user', origin: 'sparky', source_ref: 'gone' }, { c1: 'x' })).toBe('Drafted by Sparky');
  expect(originLabel({ source: 'user', origin: 'url', source_ref: `https://github.com/o/r@${'a'.repeat(40)}` })).toBe(
    'Imported from https://github.com/o/r (aaaaaaa)'
  );
});

describe('skillNote', () => {
  const builtIn = { source: 'built-in', name: 'deep-dive', enabled: true, in_prompt: false, overridden_by: 'user' };
  const mine = { source: 'user', name: 'deep-dive', enabled: true, in_prompt: true, overridden_by: null };

  test('says what replaces a skill and what a skill replaces', () => {
    expect(skillNote(builtIn, [builtIn, mine])).toBe('Replaced by your own skill of the same name');
    expect(skillNote(mine, [builtIn, mine])).toBe('Replaces the built-in skill of the same name for you');
  });

  test('says why an enabled skill is left out', () => {
    expect(skillNote({ source: 'user', name: 'x', enabled: true, in_prompt: false, overridden_by: null })).toMatch(/too many/);
    expect(skillNote({ source: 'user', name: 'x', enabled: true, refused: true })).toMatch(/admin/);
  });

  test('is empty when there is nothing to say', () => {
    expect(skillNote({ source: 'built-in', name: 'a', enabled: true, in_prompt: true })).toBe('');
    expect(skillNote({ source: 'user', name: 'a', enabled: false, in_prompt: false })).toBe('');
  });
});

describe('buildSlashItems', () => {
  const prompts = [
    { name: 'ask', description: 'Ask' },
    { name: 'deep-dive', description: 'Prompt version' },
  ];

  test('lists usable skills first, with descriptions, then prompts', () => {
    const skills = [
      { name: 'deep-dive', description: 'Explore a topic', enabled: true, in_prompt: true },
      { name: 'off', description: 'Not on', enabled: false, in_prompt: false },
      { name: 'too-many', description: 'Left out', enabled: true, in_prompt: false },
    ];
    expect(buildSlashItems(prompts, skills)).toEqual([
      { name: 'deep-dive', description: 'Explore a topic', kind: 'skill' },
      { name: 'ask', description: 'Ask' },
    ]);
  });

  test('shows commands dashed, once, and a skill still hides a command of its name', () => {
    const skills = [{ name: 'deep-dive', description: 'Explore', enabled: true, in_prompt: true }];
    const old = [
      { name: 'report_issue', description: null },
      { name: 'deep_dive', description: 'Prompt version' },
      { name: 'make-plan', description: 'Plan' },
    ];
    expect(buildSlashItems(old, skills).map((i) => i.name)).toEqual(['deep-dive', 'report-issue', 'make-plan']);
  });

  test('two prompts the server keeps apart stay apart', () => {
    const both = [
      { name: 'foo_bar', description: null, prompt_name: 'foo_bar' },
      { name: 'foo-bar', description: null, prompt_name: 'foo-bar' },
    ];
    expect(buildSlashItems(both, []).map((i) => i.name)).toEqual(['foo_bar', 'foo-bar']);
  });

  test('a prompt keeps its place when no skill has its name', () => {
    expect(buildSlashItems(prompts, [])).toEqual(prompts);
    expect(buildSlashItems(undefined, undefined)).toEqual([]);
  });
});

test('splitSourceRef separates the URL from the commit or digest', () => {
  expect(splitSourceRef(`https://github.com/o/r/tree/main/x@${'b'.repeat(40)}`)).toEqual({ url: 'https://github.com/o/r/tree/main/x', version: 'bbbbbbb' });
  expect(splitSourceRef('https://e.com/a.zip@sha256:0123456789ab')).toEqual({ url: 'https://e.com/a.zip', version: '0123456' });
  expect(splitSourceRef('https://e.com/a.zip')).toEqual({ url: 'https://e.com/a.zip', version: '' });
  expect(splitSourceRef(undefined)).toEqual({ url: '', version: '' });
});
