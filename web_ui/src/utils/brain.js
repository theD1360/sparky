/**
 * Pure helpers for the Brain page: data shaping, filters, search, highlight sets, colours.
 * No React, no three.js. Everything from the API is untrusted text and is only ever rendered as text.
 */
import { palettes } from '../styles/tokens';

export const NAMESPACES = [
  { id: 'domain', label: 'Knowledge', token: '--sp-brain-domain', key: 'brainDomain' },
  { id: 'persona', label: 'About you', token: '--sp-brain-persona', key: 'brainPersona' },
  { id: 'self', label: 'About Sparky', token: '--sp-brain-self', key: 'brainSelf' },
];

/** Known types per namespace; the order picks the shade. Unknown types hash to a shade. */
export const KNOWN_TYPES = {
  domain: ['concept', 'fact', 'proposal', 'entity', 'finding'],
  persona: ['preference', 'trait', 'goal', 'style', 'fact', 'episode', 'user'],
  self: ['lesson', 'self_trait', 'value', 'self_fact', 'opinion', 'interest'],
};

export const GRAPH_LIMIT = 1500;
export const MAX_ALWAYS_LABELS = 12;
export const LABEL_MAX_CHARS = 32;
// Opacity of nodes that are not part of the highlight (search matches, hover, selection).
export const DIM_OPACITY = 0.28;
export const PENDING_DIM_OPACITY = 0.2;
export const FILTERS_KEY = 'sparky_brain_filters';
export const EPISODES_KEY = 'sparky_brain_show_episodes';
export const DOCUMENTS_KEY = 'sparky_brain_show_documents';
export const LEGEND_KEY = 'sparky_brain_legend_open';
export const DEFAULT_FILTERS = {
  namespaces: { domain: true, persona: true, self: true },
  hiddenTypes: [],
  showSimilar: true,
  listView: false,
};

export const namespaceLabel = (id) => (NAMESPACES.find((n) => n.id === id) || { label: String(id || 'Other') }).label;

/** What an entity is (the API's `kind`); the order picks the shade of its colour. */
export const ENTITY_KINDS = ['person', 'project', 'organisation', 'product', 'system', 'place', 'file', 'other'];
const ENTITY_PREFIX = 'entity:';

/**
 * Key of a node's type for filters, counts, the legend and colours. Entities are told apart by kind
 * ("entity:person"), so each kind gets its own chip and shade; everything else is its type.
 */
export const nodeTypeKey = (n) => (n && n.type === 'entity' ? `${ENTITY_PREFIX}${n.kind || 'other'}` : (n && n.type) || 'other');

/** "self_trait" -> "Self trait"; "entity:person" -> "Entity: person"; findings are always shown as unverified. */
export const typeLabel = (type) => {
  const raw = String(type || 'other');
  if (raw === 'finding') return 'Finding (unverified)';
  if (raw.startsWith(ENTITY_PREFIX)) return `Entity: ${raw.slice(ENTITY_PREFIX.length).replace(/_/g, ' ') || 'other'}`;
  const t = raw.replace(/_/g, ' ').trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
};

// ---------------------------------------------------------------- colours

const hex = (c) => /^#([0-9a-f]{6})$/i.exec(c || '');
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function toRgb(color) {
  const h = hex(color);
  if (h) return [0, 2, 4].map((i) => parseInt(h[1].slice(i, i + 2), 16));
  const m = /rgba?\(\s*(\d+)[ ,]+(\d+)[ ,]+(\d+)/i.exec(color || '');
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function rgbToHsl([r, g, b]) {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  const d = max - min;
  if (d === 0) return [0, 0, l];
  const s = d / (1 - Math.abs(2 * l - 1));
  let h;
  if (max === rn) h = ((gn - bn) / d) % 6;
  else if (max === gn) h = (bn - rn) / d + 2;
  else h = (rn - gn) / d + 4;
  return [(h * 60 + 360) % 360, s, l];
}

/** Shade slots, applied as a lightness offset to the namespace colour. */
const SHADES = [0, -0.12, 0.12, -0.22, 0.22, -0.06, 0.06, -0.17, 0.17];

function hashString(s) {
  let h = 0;
  for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h;
}

/** Index of a type among the known types of its namespace, or a stable hash slot for an unknown one. */
export function shadeIndex(namespace, type) {
  const known = KNOWN_TYPES[namespace] || [];
  const i = known.indexOf(type);
  return i >= 0 ? i : known.length + (hashString(`${namespace}:${type}`) % (SHADES.length - known.length || 1));
}

/** Base colour of a namespace from a palette ({domain, persona, self, ...}); unknown namespaces use `muted`. */
export function namespaceColor(namespace, palette) {
  return (palette && (palette[namespace] || palette.muted)) || palettes.dark.textMuted;
}

/**
 * Colour of one type: the namespace colour shifted in lightness. Always returns a CSS colour string,
 * also for unknown types and unknown namespaces.
 */
export function typeColor(namespace, type, palette) {
  if (namespace === 'persona' && type === 'episode' && palette && palette.episode) return palette.episode;
  if (type === 'document' && palette && palette.document) return palette.document;
  if (String(type).startsWith(ENTITY_PREFIX)) {
    // Entities have their own token colour, shaded by kind (the shape differs too, see BrainGraph3D).
    const kindIndex = Math.max(0, ENTITY_KINDS.indexOf(String(type).slice(ENTITY_PREFIX.length)));
    const ergb = toRgb((palette && palette.entity) || namespaceColor(namespace, palette));
    if (!ergb) return (palette && palette.entity) || namespaceColor(namespace, palette);
    const [eh, es, el] = rgbToHsl(ergb);
    const l3 = clamp(el + SHADES[kindIndex % SHADES.length], 0.25, 0.8);
    return `hsl(${Math.round(eh)}, ${Math.round(es * 100)}%, ${Math.round(l3 * 100)}%)`;
  }
  const base = namespaceColor(namespace, palette);
  const rgb = toRgb(base);
  if (!rgb) return base;
  const [h, s, l] = rgbToHsl(rgb);
  const shift = SHADES[shadeIndex(namespace, type) % SHADES.length];
  const l2 = clamp(l + shift, 0.25, 0.8);
  return `hsl(${Math.round(h)}, ${Math.round(s * 100)}%, ${Math.round(l2 * 100)}%)`;
}

/** Read the colours the graph needs from the --sp-* variables (live theme). Falls back to the dark tokens. */
export function readBrainPalette(el, mode = 'dark') {
  const fallback = palettes[mode] || palettes.dark;
  let style = null;
  try {
    style = el && typeof window !== 'undefined' ? window.getComputedStyle(el) : null;
  } catch (e) {
    style = null;
  }
  const get = (name, fb) => {
    const v = style && style.getPropertyValue(name);
    return v && v.trim() ? v.trim() : fb;
  };
  return {
    domain: get('--sp-brain-domain', fallback.brainDomain),
    persona: get('--sp-brain-persona', fallback.brainPersona),
    self: get('--sp-brain-self', fallback.brainSelf),
    episode: get('--sp-brain-episode', fallback.brainEpisode),
    entity: get('--sp-brain-entity', fallback.brainEntity),
    // Documents are neutral (not a blue, purple, teal, orange or pink), and a cube on the map.
    document: get('--sp-text-secondary', fallback.textSecondary),
    muted: get('--sp-text-muted', fallback.textMuted),
    text: get('--sp-text', fallback.text),
    bg: get('--sp-bg', fallback.bg),
    bgPaper: get('--sp-bg-paper', fallback.bgPaper),
    border: get('--sp-border', fallback.border),
    borderStrong: get('--sp-border-strong', fallback.borderStrong),
  };
}

// ---------------------------------------------------------------- data shaping

const num = (v, d = 0) => (typeof v === 'number' && Number.isFinite(v) ? v : d);

/** Defensive copy of an API node: bad or missing fields never reach the renderers. */
export function normalizeNode(n) {
  return {
    id: String(n.id),
    namespace: typeof n.namespace === 'string' ? n.namespace : 'domain',
    type: typeof n.type === 'string' && n.type ? n.type : 'other',
    label: typeof n.label === 'string' && n.label ? n.label : String(n.id),
    summary: typeof n.summary === 'string' ? n.summary : '',
    kind: typeof n.kind === 'string' && n.kind ? n.kind : undefined,
    weight: clamp(num(n.weight, 0.3), 0, 1),
    evidence: num(n.evidence, 0),
    active: n.active !== false,
    updated_at: n.updated_at || null,
    x: num(n.x, undefined),
    y: num(n.y, undefined),
    z: num(n.z, undefined),
  };
}

/** The graph as the page uses it: normalised nodes and only the links whose ends exist. */
export function shapeGraph(data) {
  const nodes = ((data && data.nodes) || []).filter((n) => n && n.id !== undefined && n.id !== null).map(normalizeNode);
  const ids = new Set(nodes.map((n) => n.id));
  const links = ((data && data.links) || [])
    .filter((l) => l && ids.has(String(l.source)) && ids.has(String(l.target)))
    .map((l, i) => ({
      id: l.id !== undefined ? String(l.id) : `l${i}`,
      source: String(l.source),
      target: String(l.target),
      kind: l.kind === 'similar' ? 'similar' : 'edge',
      relation: typeof l.relation === 'string' ? l.relation : '',
      weight: clamp(num(l.weight, 0.3), 0, 1),
      relevance: typeof l.relevance === 'number' && Number.isFinite(l.relevance) ? clamp(l.relevance, 0, 1) : undefined,
      similarity: typeof l.similarity === 'number' && Number.isFinite(l.similarity) ? clamp(l.similarity, 0, 1) : undefined,
    }));
  const stats = (data && data.stats) || {};
  return { nodes, links, stats, generatedAt: (data && data.generated_at) || null };
}

/** Types present, with counts (stats.by_type when it gives a number for the type, else counted). */
export function typeCounts(nodes, stats) {
  const counted = {};
  nodes.forEach((n) => {
    const key = nodeTypeKey(n);
    counted[key] = (counted[key] || 0) + 1;
  });
  const byType = (stats && stats.by_type) || {};
  // stats.by_type counts entities as one type; their kinds are counted from the nodes.
  return Object.keys(counted)
    .sort((a, b) => counted[b] - counted[a] || a.localeCompare(b))
    .map((type) => ({ type, count: typeof byType[type] === 'number' && !type.startsWith(ENTITY_PREFIX) ? byType[type] : counted[type] }));
}

export function namespaceCounts(nodes, stats) {
  const counted = {};
  nodes.forEach((n) => {
    counted[n.namespace] = (counted[n.namespace] || 0) + 1;
  });
  const by = (stats && stats.by_namespace) || {};
  const out = {};
  NAMESPACES.forEach(({ id }) => {
    out[id] = typeof by[id] === 'number' ? by[id] : counted[id] || 0;
  });
  return out;
}

/** Apply namespace/type/similarity filters. Links lose their ends when a node is filtered out. */
export function filterGraph(graph, filters = DEFAULT_FILTERS) {
  const f = { ...DEFAULT_FILTERS, ...filters, namespaces: { ...DEFAULT_FILTERS.namespaces, ...(filters.namespaces || {}) } };
  const hidden = new Set(f.hiddenTypes || []);
  const nodes = graph.nodes.filter((n) => f.namespaces[n.namespace] !== false && !hidden.has(nodeTypeKey(n)));
  const ids = new Set(nodes.map((n) => n.id));
  const links = graph.links.filter(
    (l) => (f.showSimilar || l.kind !== 'similar') && ids.has(l.source) && ids.has(l.target)
  );
  return { nodes, links };
}

const norm = (s) => String(s || '').toLowerCase();

/** Nodes matching the query over label and summary, best first (label start, label contains, summary). */
export function searchNodes(nodes, query) {
  const q = norm(query).trim();
  if (!q) return [];
  const scored = [];
  nodes.forEach((n) => {
    const label = norm(n.label);
    let score = 0;
    if (label.startsWith(q)) score = 3;
    else if (label.includes(q)) score = 2;
    else if (norm(n.summary).includes(q)) score = 1;
    if (score) scored.push({ n, score });
  });
  scored.sort((a, b) => b.score - a.score || b.n.weight - a.n.weight || a.n.label.localeCompare(b.n.label));
  return scored.map((s) => s.n);
}

/** id -> Set of neighbour ids (links from either end). */
export function buildAdjacency(links) {
  const adj = new Map();
  const add = (a, b) => {
    if (!adj.has(a)) adj.set(a, new Set());
    adj.get(a).add(b);
  };
  links.forEach((l) => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    add(s, t);
    add(t, s);
  });
  return adj;
}

/**
 * The ids to keep lit: the hovered node and its neighbours, else the search matches, else the selected
 * node and its neighbours. null means nothing is highlighted (nothing is dimmed).
 */
export function highlightSet({ hoverId, selectedId, matches, adjacency }) {
  const around = (id) => new Set([id, ...(adjacency.get(id) || [])]);
  if (hoverId) return around(hoverId);
  if (matches && matches.length) return new Set(matches.map((m) => m.id));
  if (selectedId) return around(selectedId);
  return null;
}

/** Labels that are always shown: the top-weighted nodes among those given, capped. */
export function topLabelIds(nodes, cap = MAX_ALWAYS_LABELS) {
  return new Set(
    [...nodes]
      .sort((a, b) => b.weight - a.weight || a.label.localeCompare(b.label))
      .slice(0, cap)
      .map((n) => n.id)
  );
}

/** Single-line label text: at most `max` characters, with an ellipsis. */
export function truncateLabel(label, max = LABEL_MAX_CHARS) {
  const t = String(label || '').replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

/** Sphere radius from weight (0..1): a readable minimum, a wide range. Scene units (the cloud spans about +-100). */
export const nodeRadius = (weight) => 3.4 + clamp(num(weight, 0), 0, 1) * 7.6;

/** Radius of the glow around a node, proportional to the node; larger when hovered or selected. */
export const haloRadius = (radius, emphasised) => radius * (emphasised ? 6 : 4);

/** Opacity of a node's core sphere for a style state ('on', 'dim', 'pending', 'pendingDim'). */
export function nodeOpacity(state) {
  if (state === 'dim') return DIM_OPACITY;
  if (state === 'pending') return 0.55;
  if (state === 'pendingDim') return PENDING_DIM_OPACITY;
  return 1;
}

/**
 * Whether a link stays lit. While searching, a link to a match stays visible (one end is enough);
 * for hover and selection both ends must be in the highlighted set.
 */
export function linkIsLit(highlight, sourceId, targetId, searching = false) {
  if (!highlight) return true;
  const s = highlight.has(sourceId);
  const t = highlight.has(targetId);
  return searching ? s || t : s && t;
}

/**
 * Which labels to consider, in priority order: [{ id, force }]. The hovered and selected nodes are forced;
 * then their neighbours (heaviest first), or the search matches, then the top-weighted nodes that are lit.
 * Overlap is resolved later (pickLabelIds), dropping the lower-priority one.
 */
export function labelCandidates({ nodes, topIds, highlight, hoverId, selectedId, searching = false, neighbourCap = 12, matchCap = 8 }) {
  const byWeight = (a, b) => b.weight - a.weight || a.label.localeCompare(b.label);
  const out = [];
  const seen = new Set();
  const add = (id, force = false) => {
    if (seen.has(id)) return;
    seen.add(id);
    out.push({ id, force });
  };
  if (hoverId) add(hoverId, true);
  if (selectedId) add(selectedId, true);
  const lit = (n) => !highlight || highlight.has(n.id);
  if (highlight && (hoverId || selectedId) && !searching) {
    nodes
      .filter((n) => highlight.has(n.id))
      .sort(byWeight)
      .slice(0, neighbourCap)
      .forEach((n) => add(n.id));
  } else if (highlight && searching) {
    nodes
      .filter((n) => highlight.has(n.id))
      .sort(byWeight)
      .slice(0, matchCap)
      .forEach((n) => add(n.id));
  }
  nodes
    .filter((n) => topIds.has(n.id) && lit(n))
    .sort(byWeight)
    .forEach((n) => add(n.id));
  return out;
}

/**
 * Greedy label placement: walk the candidates in priority order and keep one when no kept label's anchor is
 * within `minDistance` pixels. Forced candidates are always kept. `anchors` maps id -> {x, y} in pixels
 * (a missing anchor means the node is off screen or behind the camera: dropped).
 */
export function pickLabelIds(candidates, anchors, minDistance = 80) {
  const kept = [];
  const ids = new Set();
  candidates.forEach(({ id, force }) => {
    const a = anchors.get(id);
    if (!a) return;
    const clash = kept.some((k) => Math.hypot(k.x - a.x, k.y - a.y) < minDistance);
    if (clash && !force) return;
    kept.push(a);
    ids.add(id);
  });
  return ids;
}

/** Fade for labels far from the camera: 1 at the front of the cloud, down to 0.15, 0 well behind it. */
export function labelOpacity(distance, centerDistance, cloudRadius) {
  const r = Math.max(cloudRadius, 1);
  if (distance > centerDistance + r * 1.6) return 0;
  const t = clamp((distance - (centerDistance - r)) / (2 * r), 0, 1);
  return 1 - 0.85 * t;
}

/**
 * World scale of a sprite with sizeAttenuation=false so it is `labelPx` tall on screen at any distance
 * (three.js multiplies the scale by the depth, so only the field of view and the viewport matter).
 */
export function labelSpriteScale(labelPx, viewportHeight, fovDeg) {
  if (!viewportHeight) return 0;
  return ((labelPx / viewportHeight) * 2 * Math.tan((fovDeg * Math.PI) / 360));
}

// ---------------------------------------------------------------- camera math (no three.js)

const vlen = (v) => Math.hypot(v.x, v.y, v.z);
const vnorm = (v) => {
  const l = vlen(v) || 1;
  return { x: v.x / l, y: v.y / l, z: v.z / l };
};
const vcross = (a, b) => ({ x: a.y * b.z - a.z * b.y, y: a.z * b.x - a.x * b.z, z: a.x * b.y - a.y * b.x });
const vadd = (a, b, k = 1) => ({ x: a.x + b.x * k, y: a.y + b.y * k, z: a.z + b.z * k });

/** Direction (from the target to the camera) of the default and reset view. */
export const DEFAULT_VIEW_DIRECTION = vnorm({ x: 0.35, y: 0.25, z: 1 });

/** Bounding sphere of points ({x, y, z, r?}): the centre of their box, radius to the farthest point plus its r. */
export function boundingSphere(points) {
  const pts = points.filter((p) => p && [p.x, p.y, p.z].every((v) => typeof v === 'number' && Number.isFinite(v)));
  if (!pts.length) return { center: { x: 0, y: 0, z: 0 }, radius: 0 };
  const lo = { x: Infinity, y: Infinity, z: Infinity };
  const hi = { x: -Infinity, y: -Infinity, z: -Infinity };
  pts.forEach((p) => ['x', 'y', 'z'].forEach((k) => {
    lo[k] = Math.min(lo[k], p[k]);
    hi[k] = Math.max(hi[k], p[k]);
  }));
  const center = { x: (lo.x + hi.x) / 2, y: (lo.y + hi.y) / 2, z: (lo.z + hi.z) / 2 };
  const radius = Math.max(...pts.map((p) => vlen({ x: p.x - center.x, y: p.y - center.y, z: p.z - center.z }) + (p.r || 0)));
  return { center, radius };
}

/**
 * Camera distance at which a sphere of `radius` takes `fill` (0..1) of the smaller screen half-extent.
 * `fovDeg` is the vertical field of view; `aspect` is width / height of the area that stays visible.
 */
export function distanceToFit(radius, fovDeg, aspect, fill = 1) {
  const v = (fovDeg * Math.PI) / 360;
  const h = Math.atan(Math.tan(v) * Math.max(aspect, 0.1));
  return radius / (Math.max(fill, 0.05) * Math.sin(Math.min(v, h)));
}

/**
 * Fit-to-bounds of the visible nodes: look at the middle of the cloud from `direction`, far enough that the
 * cloud fills about `fill` of the canvas. Returns { position, lookAt, distance }.
 */
export function fitCamera({ points, fov, aspect, fill = 0.7, direction = DEFAULT_VIEW_DIRECTION, minDistance = 80, coreShare = 1 }) {
  // `coreShare` < 1 frames only that share of the points closest to the middle, so a few stray nodes
  // far from the cloud do not shrink everything else to a dot (they stay reachable by zooming out).
  let framed = points;
  if (coreShare < 1 && points.length >= 10) {
    const { center: mid } = boundingSphere(points);
    const finite = points.filter((p) => p && [p.x, p.y, p.z].every((v) => typeof v === 'number' && Number.isFinite(v)));
    const keep = Math.max(1, Math.ceil(finite.length * coreShare));
    framed = finite
      .map((p) => ({ p, d: vlen({ x: p.x - mid.x, y: p.y - mid.y, z: p.z - mid.z }) }))
      .sort((a, b) => a.d - b.d)
      .slice(0, keep)
      .map((e) => e.p);
  }
  const { center, radius } = boundingSphere(framed);
  const distance = Math.max(minDistance, distanceToFit(Math.max(radius, 1), fov, aspect, fill));
  const d = vnorm(direction);
  return { position: vadd(center, d, distance), lookAt: center, distance };
}

/**
 * Fly-to framing: the selected node and its direct neighbours fit (sphere around the node), clamped to a
 * minimum of several node radii and a maximum. The look-at point is shifted so the node sits in the part of
 * the canvas the detail panel leaves free: `rightInset` px covered on the right, `bottomInset` px at the bottom.
 * Returns { position, lookAt, distance }.
 */
export function flyToFraming({
  node,
  neighbours = [],
  fov,
  width,
  height,
  rightInset = 0,
  bottomInset = 0,
  direction = DEFAULT_VIEW_DIRECTION,
  fill = 0.8,
  minRadii = 8,
  maxDistance = 300,
}) {
  const r = nodeRadius(node.weight);
  let reach = r;
  neighbours.forEach((o) => {
    if ([o.x, o.y, o.z].every((v) => typeof v === 'number')) {
      reach = Math.max(reach, vlen({ x: o.x - node.x, y: o.y - node.y, z: o.z - node.z }) + nodeRadius(o.weight));
    }
  });
  const visibleW = Math.max(width - rightInset, width * 0.4);
  const visibleH = Math.max(height - bottomInset, height * 0.4);
  const aspect = visibleW / visibleH;
  const distance = Math.min(maxDistance, Math.max(minRadii * r, distanceToFit(reach * 1.1, fov, aspect, fill)));
  const d = vnorm(direction);
  const forward = { x: -d.x, y: -d.y, z: -d.z };
  let right = vcross(forward, { x: 0, y: 1, z: 0 });
  if (vlen(right) < 1e-6) right = { x: 1, y: 0, z: 0 };
  right = vnorm(right);
  const up = vnorm(vcross(right, forward));
  const worldPerPx = (2 * distance * Math.tan((fov * Math.PI) / 360)) / Math.max(height, 1);
  // Look right of / below the node, so the node appears left of / above the centre of the canvas.
  let lookAt = vadd({ x: node.x, y: node.y, z: node.z }, right, (rightInset / 2) * worldPerPx);
  lookAt = vadd(lookAt, up, -(bottomInset / 2) * worldPerPx);
  return { position: vadd(lookAt, d, distance), lookAt, distance };
}

/** True when the visible set changed enough (by the share of ids added or removed) to be worth re-framing. */
export function visibleSetChanged(prevIds, nextIds, threshold = 0.25) {
  if (!prevIds || prevIds.size === 0) return nextIds.size > 0;
  let diff = 0;
  nextIds.forEach((id) => {
    if (!prevIds.has(id)) diff += 1;
  });
  prevIds.forEach((id) => {
    if (!nextIds.has(id)) diff += 1;
  });
  return diff / Math.max(prevIds.size, nextIds.size, 1) > threshold;
}

/** Palettes are equal when every colour is: used to avoid rebuilding the scene for an identical re-read. */
export function paletteEqual(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => a[k] === b[k]);
}

/** How long a new node pulses, and how long a removed node lingers to fade out (ms). */
export const BORN_MS = 3000;
export const GONE_MS = 600;
const PLACE_JITTER = 8;

const endOf = (end) => (end && typeof end === 'object' ? end.id : end);
const linkKey = (l) =>
  `${l.id}|${endOf(l.source)}|${endOf(l.target)}|${l.kind}|${typeof l.relevance === 'number' ? l.relevance.toFixed(2) : ''}`;

/** Small stable offset (-1..1) per id and axis, so nodes born together do not sit on one point. */
const jitter = (id, axis) => ((hashString(`${id}:${axis}`) % 2001) / 1000 - 1) * PLACE_JITTER;

/**
 * Merge a fresh graph into the one the renderer holds, without disturbing it. Node objects are reused
 * (they carry the live x/y/z and velocity from the layout), so existing nodes keep their positions; the
 * previous graph object and its arrays are never changed. Returns `prev` itself when nothing changed.
 *
 * With `live` (a refetch of the same data, not a filter change), nodes that are new get `bornAt: now` and are
 * placed near the average position of their already-placed neighbours (else at the server's x/y/z), and nodes
 * that disappeared stay for GONE_MS with `goneAt: now`, then are dropped. Without `live` they are not marked.
 * The result carries `delta: { added, removed }` (counts of this merge) and a bumped `visualVersion` whenever a node's
 * look changed in place. Mutates the reused node objects, so call it from an effect, never while rendering.
 */
export function mergeGraph(prev, next, now = Date.now(), { live = true } = {}) {
  const prevNodes = (prev && prev.nodes) || [];
  const old = new Map(prevNodes.map((n) => [n.id, n]));
  const nextIds = new Set(next.nodes.map((n) => n.id));
  const marking = live && prevNodes.length > 0;
  let visualChanged = false;
  let marked = false;
  const fresh = [];
  const nodes = next.nodes.map((n) => {
    const o = old.get(n.id);
    if (!o) {
      const c = { ...n, sx: n.x, sy: n.y, sz: n.z };
      if (marking) {
        c.bornAt = now;
        fresh.push(c);
        marked = true;
      }
      return c;
    }
    if (o.goneAt) {
      o.goneAt = undefined;
      visualChanged = true;
    }
    ['namespace', 'type', 'kind', 'label', 'weight', 'active'].forEach((k) => {
      if (o[k] !== n[k]) visualChanged = true;
    });
    ['namespace', 'type', 'kind', 'label', 'summary', 'weight', 'evidence', 'active', 'updated_at'].forEach((k) => {
      o[k] = n[k];
    });
    // The semantic position the layout is pulled towards; the live x/y/z stay with the simulation.
    o.sx = n.x;
    o.sy = n.y;
    o.sz = n.z;
    return o;
  });
  // New nodes start beside the neighbours that are already placed, so they grow out of the cluster.
  const freshSet = new Set(fresh);
  const placed = new Map(nodes.filter((n) => !freshSet.has(n) && typeof n.x === 'number' && typeof n.y === 'number' && typeof n.z === 'number').map((n) => [n.id, n]));
  fresh.forEach((c) => {
    const near = next.links
      .map((l) => (l.source === c.id ? placed.get(l.target) : l.target === c.id ? placed.get(l.source) : null))
      .filter(Boolean);
    if (!near.length) return;
    const avg = (k) => near.reduce((sum, n) => sum + n[k], 0) / near.length;
    c.x = avg('x') + jitter(c.id, 'x');
    c.y = avg('y') + jitter(c.id, 'y');
    c.z = avg('z') + jitter(c.id, 'z');
  });
  let removed = 0;
  const ghosts = [];
  prevNodes.forEach((o) => {
    if (nextIds.has(o.id)) return;
    if (o.goneAt) {
      if (now - o.goneAt < GONE_MS) ghosts.push(o);
    } else if (marking) {
      o.goneAt = now;
      ghosts.push(o);
      removed += 1;
      marked = true;
    }
  });
  const all = [...nodes, ...ghosts];
  const sameNodes = prev && prevNodes.length === all.length && all.every((n, i) => prevNodes[i] === n);
  const sameLinks = prev && prev.links.length === next.links.length && next.links.every((l, i) => linkKey(l) === linkKey(prev.links[i]));
  const version = ((prev && prev.visualVersion) || 0) + (visualChanged || !(sameNodes && sameLinks) ? 1 : 0);
  if (sameNodes && sameLinks && !marked) {
    prev.visualVersion = version;
    return prev;
  }
  // The graph library rewrites link ends to node objects in place, so give it fresh link objects.
  return { nodes: all, links: next.links.map((l) => ({ ...l })), visualVersion: version, delta: { added: fresh.length, removed } };
}

/** Keep the simulation steady across refetches and filter changes (nothing is marked as new or gone). */
export const reconcileGraph = (prev, next) => mergeGraph(prev, next, 0, { live: false });

/** Scale multipliers for a node's sphere and glow while it is new (pulse) or leaving (shrink); `active` is false at rest. */
export function lifeScale(node, now, reduced = false) {
  if (typeof node.goneAt === 'number') {
    const k = reduced ? 1 : 1 - clamp((now - node.goneAt) / GONE_MS, 0, 1);
    return { core: k, halo: k, active: true };
  }
  const age = typeof node.bornAt === 'number' ? now - node.bornAt : BORN_MS;
  if (age >= BORN_MS) return { core: 1, halo: 1, active: false };
  const fade = 1 - age / BORN_MS;
  if (reduced) return { core: 1, halo: 1 + fade, active: true };
  const wave = (1 + Math.sin((age / 1000) * 2 * Math.PI * 1.5)) / 2;
  return { core: Math.max(0.05, Math.min(1, age / 400)), halo: 1 + 1.8 * fade * (0.4 + 0.6 * wave), active: true };
}

/** "+3 new, -1 removed" for a merge delta; '' when nothing changed. */
export function deltaMessage(delta) {
  const parts = [];
  if (delta && delta.added > 0) parts.push(`+${delta.added} new`);
  if (delta && delta.removed > 0) parts.push(`-${delta.removed} removed`);
  return parts.join(', ');
}

// ---------------------------------------------------------------- connection strength

// Calibrated on real edge relevance (log-scaled weight x similarity x recency): most connections sit in
// 0.2-0.32, so these cut them into roughly a fifth Strong, three fifths Moderate and the rest Weak.
export const STRONG_RELEVANCE = 0.3;
export const MODERATE_RELEVANCE = 0.22;

/** 'Strong' (>= 0.5), 'Moderate' (>= 0.25) or 'Weak'. */
export function relevanceLabel(r) {
  const v = num(r, 0);
  if (v >= STRONG_RELEVANCE) return 'Strong';
  if (v >= MODERATE_RELEVANCE) return 'Moderate';
  return 'Weak';
}

/** Line look from relevance (0..1; unknown counts as middling): { opacity, width }. */
export function edgeVisual(relevance) {
  const r = clamp(num(relevance, 0.5), 0, 1);
  return { opacity: 0.2 + 0.8 * r, width: 0.2 + 0.5 * r };
}

/** A link's relevance: its own, else (for similar links) its weight, else undefined (unknown). */
export const linkRelevance = (l) => (typeof l.relevance === 'number' ? l.relevance : l.kind === 'similar' && typeof l.weight === 'number' ? l.weight : undefined);

/** Hide links weaker than `min`; links with no relevance are kept. */
export function filterLinksByMinRelevance(links, min) {
  if (!(min > 0)) return links;
  return links.filter((l) => {
    const r = linkRelevance(l);
    return r === undefined || r >= min;
  });
}

/** Neighbours (detail panel list) weaker than `min` are hidden, like links on the map; unknown strength stays. */
export function filterNeighboursByMinRelevance(neighbors, min) {
  if (!(min > 0)) return neighbors;
  return neighbors.filter((nb) => typeof nb.relevance !== 'number' || nb.relevance >= min);
}

/**
 * "Everything known about <entity>": the notes linked to it (relation ABOUT, pointing at the entity), grouped by
 * type and ordered by connection strength (strongest first; groups by their strongest note), weak notes hidden
 * below `min`. Returns [{ type, label, notes: [neighbour...] }].
 */
export function entityNoteGroups(neighbors, min = 0) {
  const notes = filterNeighboursByMinRelevance(
    (neighbors || []).filter((nb) => nb.relation === 'ABOUT' && nb.direction === 'in'),
    min
  );
  const by = new Map();
  notes.forEach((nb) => {
    const key = `${nb.namespace}:${nb.type}`;
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(nb);
  });
  const strength = (nb) => (typeof nb.relevance === 'number' ? nb.relevance : 0);
  return Array.from(by.entries())
    .map(([key, list]) => {
      const sorted = [...list].sort((a, b) => strength(b) - strength(a) || a.label.localeCompare(b.label));
      const first = sorted[0];
      return { type: key, label: `${typeLabel(first.type)}${first.namespace === 'persona' ? ' (about a person)' : ''}`, notes: sorted };
    })
    .sort((a, b) => strength(b.notes[0]) - strength(a.notes[0]) || a.label.localeCompare(b.label));
}

/** Confirm text of Forget: an entity goes without its notes, and the text says so. */
export function forgetMessage(node) {
  if (!node) return '';
  if (node.type === 'entity') {
    return `Sparky will forget "${node.label}" as a thing and drop its links to the notes about it. The notes themselves stay. This can't be undone.`;
  }
  return `Sparky will forget "${node.label}". This can't be undone.`;
}

/** `color` with an alpha (hex colours only; anything else is returned as it is). */
export function withAlpha(color, alpha) {
  const rgb = toRgb(color);
  return rgb ? `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${clamp(alpha, 0, 1).toFixed(2)})` : color;
}

// ---------------------------------------------------------------- episodes

/** Params of the graph request; the flag is part of the query key, so each setting caches on its own. */
export const brainGraphParams = (includeEpisodes, includeDocuments = false) => ({
  namespaces: 'domain,persona,self',
  limit: GRAPH_LIMIT,
  include_episodes: Boolean(includeEpisodes),
  include_documents: Boolean(includeDocuments),
});

export function readShowEpisodes(storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    return storage.getItem(EPISODES_KEY) === 'true';
  } catch (e) {
    return false;
  }
}

export function writeShowEpisodes(on, storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    storage.setItem(EPISODES_KEY, on ? 'true' : 'false');
  } catch (e) {
    /* storage unavailable: the choice just does not persist */
  }
}

export function readShowDocuments(storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    return storage.getItem(DOCUMENTS_KEY) === 'true';
  } catch (e) {
    return false;
  }
}

export function writeShowDocuments(on, storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    storage.setItem(DOCUMENTS_KEY, on ? 'true' : 'false');
  } catch (e) {
    /* storage unavailable: the choice just does not persist */
  }
}

/** The remembered legend state: true/false, or null when the user never chose (the page then picks by screen size). */
export function readLegendOpen(storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    const v = storage.getItem(LEGEND_KEY);
    return v === 'true' ? true : v === 'false' ? false : null;
  } catch (e) {
    return null;
  }
}

export function writeLegendOpen(open, storage = typeof window !== 'undefined' ? window.localStorage : null) {
  try {
    storage.setItem(LEGEND_KEY, open ? 'true' : 'false');
  } catch (e) {
    /* storage unavailable: the choice just does not persist */
  }
}

/** Source line of a document node's detail: "Uploaded", "Written by Sparky · Unreviewed", "Chat attachment · Kept". */
export function documentSourceLabel(doc) {
  if (!doc) return '';
  if (doc.source === 'generated') return `Written by Sparky · ${doc.reviewed ? 'Reviewed' : 'Unreviewed'}`;
  if (doc.source === 'chat_upload') return `Chat attachment · ${doc.kept ? 'Kept' : 'Not kept'}`;
  return 'Uploaded';
}

/** Group nodes for the accessible list: namespace -> type -> nodes (heaviest first). */
export function groupForList(nodes) {
  const out = [];
  const ordered = [...NAMESPACES.map((n) => n.id), ...Array.from(new Set(nodes.map((n) => n.namespace))).filter((id) => !NAMESPACES.some((n) => n.id === id))];
  ordered.forEach((ns) => {
    const inNs = nodes.filter((n) => n.namespace === ns);
    if (!inNs.length) return;
    const types = Array.from(new Set(inNs.map(nodeTypeKey))).sort();
    out.push({
      namespace: ns,
      label: namespaceLabel(ns),
      count: inNs.length,
      types: types.map((type) => ({
        type,
        nodes: inNs.filter((n) => nodeTypeKey(n) === type).sort((a, b) => b.weight - a.weight || a.label.localeCompare(b.label)),
      })),
    });
  });
  return out;
}

// ---------------------------------------------------------------- safety, storage, environment

/** Only http/https URLs become links; anything else (javascript:, data:, relative) is dropped. */
export function safeHttpUrl(url) {
  try {
    const u = new URL(String(url));
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : null;
  } catch (e) {
    return null;
  }
}

export function readFilters() {
  try {
    const raw = JSON.parse(window.localStorage.getItem(FILTERS_KEY));
    if (!raw || typeof raw !== 'object') return DEFAULT_FILTERS;
    return {
      namespaces: { ...DEFAULT_FILTERS.namespaces, ...(raw.namespaces && typeof raw.namespaces === 'object' ? raw.namespaces : {}) },
      hiddenTypes: Array.isArray(raw.hiddenTypes) ? raw.hiddenTypes.filter((t) => typeof t === 'string') : [],
      showSimilar: raw.showSimilar !== false,
      listView: raw.listView === true,
    };
  } catch (e) {
    return DEFAULT_FILTERS;
  }
}

export function writeFilters(filters) {
  try {
    window.localStorage.setItem(FILTERS_KEY, JSON.stringify(filters));
  } catch (e) {
    /* storage unavailable: the filters just do not persist */
  }
}

let webglCache;
/** True when a WebGL context can be created. Cached; false in jsdom and on blocked GPUs. */
export function isWebGLAvailable() {
  if (webglCache !== undefined) return webglCache;
  try {
    const canvas = document.createElement('canvas');
    webglCache = Boolean(window.WebGLRenderingContext && (canvas.getContext('webgl2') || canvas.getContext('webgl')));
  } catch (e) {
    webglCache = false;
  }
  return webglCache;
}

export const prefersReducedMotion = () => {
  try {
    return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  } catch (e) {
    return false;
  }
};

/**
 * The selection after a merge: kept while its node is still on the map, cleared once a live update removed
 * it (a removed node's detail would only 404).
 * @param {string|null} selectedId
 * @param {Array<{id: string, goneAt?: number}>} nodes
 * @returns {string|null}
 */
export function selectionAfterMerge(selectedId, nodes) {
  if (!selectedId) return null;
  const node = nodes.find((n) => n.id === selectedId);
  return node && !node.goneAt ? selectedId : null;
}
