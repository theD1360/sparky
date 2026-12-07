// Turns citations the agent writes, `[oncall-runbook.md §2]`, `[lunch-policy.md]`, `[a.md §1, §3]`,
// into <sparky-cite file="..." passage="2"> elements (rendered by CitationChip). Only mdast `text`
// nodes are touched, so code spans, code blocks and real links are left alone.
export const CITATION_RE =
  /\[([A-Za-z0-9_][A-Za-z0-9._ -]*?\.[A-Za-z0-9]{1,8})((?:\s*§\s*\d+)(?:\s*,\s*§?\s*\d+)*)?\](?!\()/g;

const SKIP = new Set(['code', 'inlineCode', 'link', 'linkReference', 'definition', 'html']);

const citationNode = (file, passage) => ({
  type: 'citation',
  data: { hName: 'sparky-cite', hProperties: { file, passage: passage ? String(passage) : '' } },
  children: [{ type: 'text', value: `${file}${passage ? ` §${passage}` : ''}` }],
});

/** Split one text value into text and citation nodes; null when there is no citation. */
export function splitCitations(value) {
  const out = [];
  let last = 0;
  CITATION_RE.lastIndex = 0;
  let m;
  while ((m = CITATION_RE.exec(value))) {
    if (m.index > last) out.push({ type: 'text', value: value.slice(last, m.index) });
    const sections = m[2] ? m[2].match(/\d+/g).map(Number) : [null];
    for (let i = 0; i < sections.length; i += 1) {
      if (i > 0) out.push({ type: 'text', value: ' ' });
      out.push(citationNode(m[1], sections[i]));
    }
    last = m.index + m[0].length;
  }
  if (!out.length) return null;
  if (last < value.length) out.push({ type: 'text', value: value.slice(last) });
  return out;
}

const walk = (node) => {
  if (!node.children || SKIP.has(node.type)) return;
  const next = [];
  node.children.forEach((child) => {
    if (child.type === 'text') {
      next.push(...(splitCitations(child.value) || [child]));
    } else {
      walk(child);
      next.push(child);
    }
  });
  node.children = next;
};

export default function remarkCitations() {
  return (tree) => walk(tree);
}
