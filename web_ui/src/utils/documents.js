export const MAX_DOCUMENT_BYTES = 10 * 1024 * 1024;
export const DOCUMENT_EXTENSIONS = ['txt', 'md', 'markdown', 'rst', 'csv', 'pdf', 'docx', 'pptx', 'xlsx', 'epub'];

const extensionOf = (name) => {
  const i = String(name || '').lastIndexOf('.');
  return i < 0 ? '' : name.slice(i + 1).toLowerCase();
};

/** A reason the file cannot be uploaded, or null when it can. */
export function documentProblem(file) {
  if (!DOCUMENT_EXTENSIONS.includes(extensionOf(file.name))) {
    return `Unsupported file type. Use ${DOCUMENT_EXTENSIONS.map((e) => `.${e}`).join(', ')}.`;
  }
  if (file.size > MAX_DOCUMENT_BYTES) return 'File is larger than 10 MB.';
  return null;
}

/** 1234 -> "1.2k", 2_500_000 -> "2.5M" (characters). */
export function formatChars(n) {
  const v = Number(n) || 0;
  if (v < 1000) return String(v);
  if (v < 1e6) return `${(v / 1e3).toFixed(v < 1e4 ? 1 : 0).replace(/\.0$/, '')}k`;
  return `${(v / 1e6).toFixed(1).replace(/\.0$/, '')}M`;
}

export function formatUploaded(value) {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/** Splits text into [{ text, match }] parts, marking case-insensitive occurrences of the query's words. */
export function highlightParts(text, query) {
  const source = String(text || '');
  const terms = Array.from(new Set(String(query || '').split(/\s+/).filter((t) => t.length > 1)));
  if (terms.length === 0) return [{ text: source, match: false }];
  const escaped = terms.sort((a, b) => b.length - a.length).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const re = new RegExp(`(${escaped.join('|')})`, 'gi');
  return source
    .split(re)
    .filter((p) => p !== '')
    .map((p) => ({ text: p, match: re.test(p) && ((re.lastIndex = 0), true) }));
}

/** 1536 -> "1.5 KB". */
export function formatBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1).replace(/\.0$/, '')} KB`;
  return `${(v / 1024 / 1024).toFixed(1).replace(/\.0$/, '')} MB`;
}

/** Saves a Blob through a temporary link (an object URL, since the file needs the auth header to fetch). */
export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Opens a blank tab. Call it synchronously in the click handler (before any await) so popup blockers allow it. */
export function openBlankTab() {
  return window.open('', '_blank');
}

/** Points a tab from openBlankTab() at a Blob. */
export function showBlobInTab(win, blob) {
  const url = URL.createObjectURL(blob);
  win.location.href = url;
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
