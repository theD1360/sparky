export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
export const ATTACHMENT_EXTENSIONS = [
  'txt', 'md', 'markdown', 'rst', 'csv', 'pdf', 'docx', 'pptx', 'xlsx', 'epub', 'json', 'xml', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf', 'log',
  'py', 'js', 'ts', 'java', 'c', 'cpp', 'h', 'hpp', 'go', 'rs', 'rb', 'php', 'sh', 'sql', 'html', 'css',
  'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp',
];
export const IMAGE_RE = /\.(jpg|jpeg|png|gif|webp|bmp)$/i;
export const DESCRIPTION_LABEL = 'Model-written description \u2014 may be wrong';

/** Attachment ids from before the document store (`file:...`) are not documents: no keep, download or open. */
export const isLegacyFileId = (id) => typeof id === 'string' && id.startsWith('file:');

/** A reason the file cannot be attached, or null. */
export function attachmentProblem(file) {
  const i = file.name.lastIndexOf('.');
  const ext = i < 0 ? '' : file.name.slice(i + 1).toLowerCase();
  if (!ATTACHMENT_EXTENSIONS.includes(ext)) return `Unsupported file type${ext ? ` (.${ext})` : ''}`;
  if (file.size > MAX_ATTACHMENT_BYTES) return 'File is larger than 10 MB';
  return null;
}

export const isImageAttachment = (file) => file.kind === 'image' || Boolean(file.name && IMAGE_RE.test(file.name));

/** "12 KB" style size, or '' when the size is unknown. */
export function formatBytes(n) {
  if (typeof n !== 'number' || !Number.isFinite(n) || n < 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}
