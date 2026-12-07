import { splitCitations, CITATION_RE } from './remarkCitations';
import remarkCitations from './remarkCitations';

const cites = (s) => (splitCitations(s) || []).filter((n) => n.type === 'citation').map((n) => n.data.hProperties);

test('matches a cited passage and a bare attachment', () => {
  expect(cites('see [oncall-runbook.md §2] now')).toEqual([{ file: 'oncall-runbook.md', passage: '2' }]);
  expect(cites('[lunch-policy.md]')).toEqual([{ file: 'lunch-policy.md', passage: '' }]);
  expect(cites('[My Notes v2.pdf §10]')).toEqual([{ file: 'My Notes v2.pdf', passage: '10' }]);
});

test('several per line, and section lists make one chip per section', () => {
  expect(cites('[a.md §1] [b.pdf §3]')).toEqual([
    { file: 'a.md', passage: '1' },
    { file: 'b.pdf', passage: '3' },
  ]);
  expect(cites('[a.md §1, §3]').map((c) => c.passage)).toEqual(['1', '3']);
});

test('keeps surrounding text', () => {
  const out = splitCitations('before [a.md §1] after');
  expect(out.map((n) => n.type)).toEqual(['text', 'citation', 'text']);
  expect(out[0].value).toBe('before ');
  expect(out[2].value).toBe(' after');
});

test('does not match links, numbers, checkboxes or plain brackets', () => {
  expect(splitCitations('[a.md](http://x)')).toBeNull();
  expect(splitCitations('[a.md §1](http://x)')).toBeNull();
  expect(splitCitations('see [1] and [x] and [ ] and [note]')).toBeNull();
  expect(splitCitations('[a.md §]')).toBeNull();
  expect(CITATION_RE.source).toBeTruthy();
});

test('the plugin skips code and links but rewrites text', () => {
  const tree = {
    type: 'root',
    children: [
      {
        type: 'paragraph',
        children: [
          { type: 'inlineCode', value: '[a.md §1]' },
          { type: 'link', url: 'x', children: [{ type: 'text', value: '[b.md §1]' }] },
          { type: 'text', value: '[c.md §1]' },
        ],
      },
      { type: 'code', value: '[d.md §1]' },
    ],
  };
  remarkCitations()(tree);
  const kids = tree.children[0].children;
  expect(kids.map((k) => k.type)).toEqual(['inlineCode', 'link', 'citation']);
  expect(kids[1].children[0].type).toBe('text');
  expect(tree.children[1].type).toBe('code');
});
