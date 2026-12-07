import {
  ENTITY_KINDS,
  KNOWN_TYPES,
  entityNoteGroups,
  filterNeighboursByMinRelevance,
  forgetMessage,
  nodeTypeKey,
  BORN_MS,
  GONE_MS,
  EPISODES_KEY,
  MODERATE_RELEVANCE,
  STRONG_RELEVANCE,
  selectionAfterMerge,
  brainGraphParams,
  deltaMessage,
  edgeVisual,
  filterLinksByMinRelevance,
  lifeScale,
  mergeGraph,
  readShowEpisodes,
  relevanceLabel,
  writeShowEpisodes,
  DEFAULT_FILTERS,
  FILTERS_KEY,
  buildAdjacency,
  filterGraph,
  groupForList,
  highlightSet,
  namespaceColor,
  namespaceCounts,
  normalizeNode,
  readBrainPalette,
  readFilters,
  reconcileGraph,
  safeHttpUrl,
  searchNodes,
  shapeGraph,
  topLabelIds,
  typeColor,
  typeCounts,
  typeLabel,
  writeFilters,
  DIM_OPACITY,
  boundingSphere,
  distanceToFit,
  fitCamera,
  flyToFraming,
  labelCandidates,
  labelOpacity,
  labelSpriteScale,
  linkIsLit,
  nodeOpacity,
  nodeRadius,
  paletteEqual,
  pickLabelIds,
  truncateLabel,
  visibleSetChanged,
} from './brain';

const node = (id, over = {}) => ({
  id,
  namespace: 'domain',
  type: 'concept',
  label: `Label ${id}`,
  summary: `Summary ${id}`,
  weight: 0.5,
  evidence: 1,
  active: true,
  updated_at: '2026-01-01T00:00:00Z',
  x: 1,
  y: 2,
  z: 3,
  ...over,
});
const link = (id, source, target, over = {}) => ({ id, source, target, kind: 'edge', relation: 'rel', weight: 0.5, ...over });

const data = () => ({
  nodes: [
    node('a', { label: 'Python', summary: 'A language', weight: 0.9 }),
    node('b', { namespace: 'persona', type: 'preference', label: 'Likes tea', summary: 'Drinks python-free tea', weight: 0.4 }),
    node('c', { namespace: 'self', type: 'lesson', label: 'Ask first', weight: 0.2, active: false }),
    node('d', { namespace: 'persona', type: 'mystery_type', label: 'Odd one', weight: 0.1 }),
  ],
  links: [link('l1', 'a', 'b'), link('l2', 'b', 'c', { kind: 'similar' }), link('l3', 'a', 'zzz')],
  stats: { nodes: 4, links: 3, by_namespace: { domain: 1, persona: 2, self: 1 }, by_type: { concept: 1, preference: 1, lesson: 1, mystery_type: 1 }, truncated: false },
  generated_at: '2026-01-01T00:00:00Z',
});

describe('shaping', () => {
  test('drops links whose ends are missing and normalises nodes', () => {
    const g = shapeGraph(data());
    expect(g.nodes).toHaveLength(4);
    expect(g.links.map((l) => l.id)).toEqual(['l1', 'l2']);
  });

  test('survives missing or malformed data', () => {
    expect(shapeGraph(undefined)).toMatchObject({ nodes: [], links: [] });
    const n = normalizeNode({ id: 7, weight: 5, namespace: 3, type: null, label: '' });
    expect(n).toMatchObject({ id: '7', namespace: 'domain', type: 'other', label: '7', weight: 1, active: true });
  });

  test('counts prefer stats and fall back to the nodes', () => {
    const g = shapeGraph(data());
    expect(namespaceCounts(g.nodes, g.stats)).toEqual({ domain: 1, persona: 2, self: 1 });
    expect(namespaceCounts(g.nodes, {})).toEqual({ domain: 1, persona: 2, self: 1 });
    expect(typeCounts(g.nodes, { by_type: { concept: 40 } }).find((t) => t.type === 'concept').count).toBe(40);
    expect(typeCounts(g.nodes, {}).map((t) => t.type)).toContain('mystery_type');
  });

  test('typeLabel is sentence case', () => {
    expect(typeLabel('self_trait')).toBe('Self trait');
    expect(typeLabel('')).toBe('Other');
    expect(typeLabel('finding')).toBe('Finding (unverified)');
  });
});

describe('filters', () => {
  const g = shapeGraph(data());

  test('namespace toggle removes nodes and their links', () => {
    const f = filterGraph(g, { ...DEFAULT_FILTERS, namespaces: { domain: true, persona: false, self: true } });
    expect(f.nodes.map((n) => n.id)).toEqual(['a', 'c']);
    expect(f.links).toEqual([]);
  });

  test('hidden types and the similarity toggle', () => {
    expect(filterGraph(g, { ...DEFAULT_FILTERS, hiddenTypes: ['lesson'] }).nodes.map((n) => n.id)).toEqual(['a', 'b', 'd']);
    const noSimilar = filterGraph(g, { ...DEFAULT_FILTERS, showSimilar: false });
    expect(noSimilar.links.map((l) => l.id)).toEqual(['l1']);
    expect(noSimilar.nodes).toHaveLength(4);
  });
});

describe('search and highlight', () => {
  const g = shapeGraph(data());

  test('ranks label start, label contains, then summary; case-insensitive', () => {
    const r = searchNodes(g.nodes, 'PYTHON');
    expect(r.map((n) => n.id)).toEqual(['a', 'b']);
    expect(searchNodes(g.nodes, '  ')).toEqual([]);
    expect(searchNodes(g.nodes, 'zzzz')).toEqual([]);
  });

  test('highlight: hover wins, then search matches, then the selection; null when nothing', () => {
    const adjacency = buildAdjacency(g.links);
    expect([...highlightSet({ hoverId: 'a', selectedId: 'c', matches: [], adjacency })].sort()).toEqual(['a', 'b']);
    expect([...highlightSet({ hoverId: null, selectedId: 'c', matches: [{ id: 'd' }], adjacency })]).toEqual(['d']);
    expect([...highlightSet({ hoverId: null, selectedId: 'b', matches: [], adjacency })].sort()).toEqual(['a', 'b', 'c']);
    expect(highlightSet({ hoverId: null, selectedId: null, matches: [], adjacency })).toBeNull();
  });

  test('adjacency accepts links whose ends were replaced by node objects', () => {
    const adj = buildAdjacency([{ source: { id: 'x' }, target: { id: 'y' } }]);
    expect([...adj.get('x')]).toEqual(['y']);
  });

  test('top labels are the heaviest, capped', () => {
    expect([...topLabelIds(g.nodes, 2)]).toEqual(['a', 'b']);
  });
});

describe('colours', () => {
  const palette = { domain: '#7aa2ff', persona: '#c084fc', self: '#2dd4bf', muted: '#a3a3a0' };

  test('types of one namespace get distinct shades; unknown types and namespaces still get a colour', () => {
    const concept = typeColor('domain', 'concept', palette);
    const fact = typeColor('domain', 'fact', palette);
    expect(concept).toMatch(/^hsl\(/);
    expect(concept).not.toBe(fact);
    expect(typeColor('domain', 'brand_new', palette)).toMatch(/^hsl\(/);
    expect(typeColor('domain', 'brand_new', palette)).toBe(typeColor('domain', 'brand_new', palette));
    expect(typeColor('weird', 'x', palette)).toMatch(/^hsl\(/);
    expect(namespaceColor('weird', palette)).toBe('#a3a3a0');
  });

  test('the self namespace knows its reflection types and gives each a distinct shade', () => {
    expect(KNOWN_TYPES.self).toEqual(expect.arrayContaining(['lesson', 'self_trait', 'self_fact', 'value', 'opinion', 'interest']));
    const colors = KNOWN_TYPES.self.map((t) => typeColor('self', t, palette));
    expect(new Set(colors).size).toBe(KNOWN_TYPES.self.length);
    expect(typeLabel('opinion')).toBe('Opinion');
    expect(typeLabel('interest')).toBe('Interest');
  });

  test('self views are counted per type so the legend and filters list them', () => {
    const g = shapeGraph({
      nodes: [
        node('o', { namespace: 'self', type: 'opinion', label: 'I think plain words win', active: true }),
        node('i', { namespace: 'self', type: 'interest', label: 'I like the Brain map', active: true }),
        node('l', { namespace: 'self', type: 'lesson', label: 'Be brief', active: true }),
      ],
      links: [{ id: 'e1', source: 'i', target: 'o', kind: 'similar', weight: 0.5, relevance: 0.5 }],
      stats: { nodes: 3, links: 1, by_namespace: { self: 3 }, by_type: { opinion: 1, interest: 1, lesson: 1 }, truncated: false },
    });
    const counts = typeCounts(g.nodes, {});
    expect(counts).toEqual(expect.arrayContaining([
      { type: 'opinion', count: 1 },
      { type: 'interest', count: 1 },
      { type: 'lesson', count: 1 },
    ]));
    expect(g.links).toHaveLength(1); // the self cluster arrives connected
  });

  test('namespaces differ in hue', () => {
    expect(typeColor('domain', 'concept', palette)).not.toBe(typeColor('persona', 'concept', palette));
  });

  test('palette is read from CSS variables and falls back to the tokens', () => {
    const el = document.createElement('div');
    el.style.setProperty('--sp-brain-domain', '#112233');
    document.body.appendChild(el);
    expect(readBrainPalette(el).domain).toBe('#112233');
    expect(readBrainPalette(el).persona).toBe('#c084fc');
    expect(readBrainPalette(el, 'light').persona).toBe('#8e3fd1');
    document.body.removeChild(el);
  });
});

describe('reconcileGraph', () => {
  test('reuses node objects and returns the same graphData when nothing changed', () => {
    const g = shapeGraph(data());
    const first = reconcileGraph(null, g);
    first.nodes[0].x = 99; // the simulation moved it
    const second = reconcileGraph(first, shapeGraph(data()));
    expect(second).toBe(first);
    expect(second.nodes[0].x).toBe(99);
  });

  test('an in-place visual change keeps node identity and the graphData but bumps visualVersion', () => {
    const first = reconcileGraph(null, shapeGraph(data()));
    const v0 = first.visualVersion;
    first.nodes[0].x = 99;
    const same = reconcileGraph(first, shapeGraph(data()));
    expect(same).toBe(first);
    expect(same.visualVersion).toBe(v0); // nothing changed: no restyle
    const d = data();
    d.nodes[0].weight = 0.1;
    const light = reconcileGraph(first, shapeGraph(d));
    expect(light).toBe(first);
    expect(light.nodes[0].weight).toBe(0.1);
    expect(light.nodes[0].x).toBe(99);
    expect(light.visualVersion).toBe(v0 + 1);
    const d2 = data();
    d2.nodes[1].label = 'Renamed';
    d2.nodes[2].active = true;
    d2.nodes[3].type = 'goal';
    const again = reconcileGraph(light, shapeGraph(d2));
    expect(again.visualVersion).toBe(v0 + 2); // one bump per change set
    const d3 = JSON.parse(JSON.stringify(d2));
    d3.nodes[0].summary = 'only the summary';
    expect(reconcileGraph(light, shapeGraph(d3)).visualVersion).toBe(v0 + 2); // not a visual field
  });

  test('keeps the semantic position as the layout anchor', () => {
    const first = reconcileGraph(null, shapeGraph(data()));
    expect([first.nodes[0].sx, first.nodes[0].sy, first.nodes[0].sz]).toEqual([1, 2, 3]);
    first.nodes[0].x = 50;
    const d = data();
    d.nodes[0].x = 7;
    const next = reconcileGraph(first, shapeGraph(d));
    expect(next.nodes[0].sx).toBe(7);
    expect(next.nodes[0].x).toBe(50);
  });

  test('a changed node keeps its position; a new node is added', () => {
    const first = reconcileGraph(null, shapeGraph(data()));
    first.nodes[0].x = 99;
    const d = data();
    d.nodes.push(node('e'));
    const second = reconcileGraph(first, shapeGraph(d));
    expect(second).not.toBe(first);
    expect(second.nodes[0]).toBe(first.nodes[0]);
    expect(second.nodes[0].x).toBe(99);
    expect(second.nodes).toHaveLength(5);
  });
});

describe('list grouping', () => {
  test('groups by namespace then type, heaviest first, unknown namespaces last', () => {
    const nodes = shapeGraph(data()).nodes.concat(normalizeNode(node('z', { namespace: 'alien' })));
    const groups = groupForList(nodes);
    expect(groups.map((g) => g.namespace)).toEqual(['domain', 'persona', 'self', 'alien']);
    expect(groups[1].types.map((t) => t.type)).toEqual(['mystery_type', 'preference']);
  });
});

describe('safety and storage', () => {
  test('only http and https URLs are links', () => {
    expect(safeHttpUrl('https://example.com/a')).toBe('https://example.com/a');
    expect(safeHttpUrl('http://example.com')).toBe('http://example.com/');
    expect(safeHttpUrl(`${'javascript'}:alert(1)`)).toBeNull();
    expect(safeHttpUrl('data:text/html,hi')).toBeNull();
    expect(safeHttpUrl('/relative')).toBeNull();
    expect(safeHttpUrl(null)).toBeNull();
  });

  test('filters round-trip through localStorage', () => {
    const f = { ...DEFAULT_FILTERS, hiddenTypes: ['fact'], showSimilar: false };
    writeFilters(f);
    expect(readFilters()).toEqual(f);
    window.localStorage.removeItem(FILTERS_KEY);
  });

  test('a failing localStorage never throws', () => {
    const get = jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const set = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(readFilters()).toEqual(DEFAULT_FILTERS);
    expect(() => writeFilters(DEFAULT_FILTERS)).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });

  test('garbage in storage falls back to defaults', () => {
    window.localStorage.setItem(FILTERS_KEY, '{not json');
    expect(readFilters()).toEqual(DEFAULT_FILTERS);
    window.localStorage.setItem(FILTERS_KEY, JSON.stringify({ hiddenTypes: 'x', namespaces: 5 }));
    expect(readFilters().hiddenTypes).toEqual([]);
    window.localStorage.removeItem(FILTERS_KEY);
  });
});

describe('radius, dimming, labels', () => {
  test('radius has a readable minimum and a wide range, clamped', () => {
    expect(nodeRadius(0)).toBeGreaterThanOrEqual(3);
    expect(nodeRadius(1)).toBeGreaterThan(nodeRadius(0) * 2.5);
    expect(nodeRadius(-5)).toBe(nodeRadius(0));
    expect(nodeRadius(9)).toBe(nodeRadius(1));
    expect(nodeRadius(undefined)).toBe(nodeRadius(0));
    expect(nodeRadius(0.5)).toBeGreaterThan(nodeRadius(0.2));
  });

  test('non-matches dim to about 25-30%, pending ones less; links to matches stay lit', () => {
    expect(DIM_OPACITY).toBeGreaterThanOrEqual(0.25);
    expect(DIM_OPACITY).toBeLessThanOrEqual(0.3);
    expect(nodeOpacity('on')).toBe(1);
    expect(nodeOpacity('dim')).toBe(DIM_OPACITY);
    expect(nodeOpacity('pendingDim')).toBeLessThan(nodeOpacity('pending'));
    const hl = new Set(['a']);
    expect(linkIsLit(null, 'x', 'y')).toBe(true);
    expect(linkIsLit(hl, 'a', 'x', true)).toBe(true); // search: one match end is enough
    expect(linkIsLit(hl, 'a', 'x', false)).toBe(false); // hover/selection: both ends
    expect(linkIsLit(hl, 'x', 'y', true)).toBe(false);
  });

  test('labels are one line with an ellipsis at 32 characters', () => {
    expect(truncateLabel('short')).toBe('short');
    const long = 'x'.repeat(50);
    expect(truncateLabel(long)).toHaveLength(32);
    expect(truncateLabel(long).endsWith('…')).toBe(true);
    expect(truncateLabel('a\n  b')).toBe('a b');
    expect(truncateLabel(null)).toBe('');
  });

  const ns = (n) => Array.from({ length: n }, (_, i) => normalizeNode(node(`n${i}`, { weight: 1 - i / 100, label: `L${String(i).padStart(2, '0')}` })));

  test('the overview always labels the 12 heaviest visible nodes', () => {
    const nodes = ns(40);
    const top = topLabelIds(nodes);
    expect(top.size).toBe(12);
    expect([...top]).toEqual(nodes.slice(0, 12).map((n) => n.id));
    const cands = labelCandidates({ nodes, topIds: top, highlight: null, hoverId: null, selectedId: null });
    expect(cands.map((c) => c.id)).toEqual(nodes.slice(0, 12).map((n) => n.id));
    expect(cands.every((c) => !c.force)).toBe(true);
  });

  test('hovered and selected nodes are forced first, then neighbours, then the top nodes that are lit', () => {
    const nodes = ns(40);
    const top = topLabelIds(nodes);
    const highlight = new Set(['n30', 'n31', 'n32']);
    const c = labelCandidates({ nodes, topIds: top, highlight, hoverId: 'n31', selectedId: 'n30', searching: false });
    expect(c.slice(0, 2)).toEqual([{ id: 'n31', force: true }, { id: 'n30', force: true }]);
    expect(c[2].id).toBe('n32');
    expect(c.filter((x) => top.has(x.id))).toHaveLength(0); // top nodes are dimmed out, so unlabelled
    const search = labelCandidates({ nodes, topIds: top, highlight: new Set(['n5', 'n20']), hoverId: null, selectedId: null, searching: true });
    expect(search.map((x) => x.id)).toEqual(['n5', 'n20']);
  });

  test('overlapping anchors drop the lower-priority label; forced ones always stay', () => {
    const cands = [{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'd', force: true }, { id: 'gone' }];
    const anchors = new Map([
      ['a', { x: 100, y: 100 }],
      ['b', { x: 130, y: 110 }], // too close to a
      ['c', { x: 400, y: 300 }],
      ['d', { x: 105, y: 104 }], // forced: kept despite the clash
    ]);
    expect([...pickLabelIds(cands, anchors, 80)]).toEqual(['a', 'c', 'd']);
  });

  test('labels far behind the cloud fade, and vanish well past it', () => {
    expect(labelOpacity(300, 400, 100)).toBe(1); // in front
    expect(labelOpacity(400, 400, 100)).toBeCloseTo(0.575, 2);
    expect(labelOpacity(500, 400, 100)).toBeCloseTo(0.15, 2);
    expect(labelOpacity(700, 400, 100)).toBe(0);
  });

  test('label sprites keep a constant on-screen size from the field of view and viewport', () => {
    const s = labelSpriteScale(20, 800, 75);
    expect(s).toBeCloseTo((20 / 800) * 2 * Math.tan((75 * Math.PI) / 360), 6);
    expect(labelSpriteScale(20, 400, 75)).toBeCloseTo(s * 2, 6); // half the height: twice the share
    expect(labelSpriteScale(20, 0, 75)).toBe(0);
  });
});

describe('camera framing', () => {
  const pts = [
    { x: -100, y: 0, z: 0 },
    { x: 100, y: 0, z: 0 },
    { x: 0, y: 50, z: -50 },
  ];

  test('bounding sphere of the visible nodes', () => {
    const { center, radius } = boundingSphere(pts);
    expect(center).toEqual({ x: 0, y: 25, z: -25 });
    expect(radius).toBeGreaterThanOrEqual(100);
    expect(boundingSphere([])).toEqual({ center: { x: 0, y: 0, z: 0 }, radius: 0 });
    expect(boundingSphere([{ x: 1, y: 2, z: 3, r: 4 }, { x: NaN, y: 0, z: 0 }]).radius).toBe(4);
  });

  test('distance to fit uses the narrower dimension', () => {
    const wide = distanceToFit(100, 75, 1.6, 1);
    const tall = distanceToFit(100, 75, 0.6, 1);
    expect(tall).toBeGreaterThan(wide);
    expect(distanceToFit(100, 75, 1.6, 0.5)).toBeCloseTo(wide * 2, 5);
    // The sphere then spans the requested share of the half-height.
    const d = distanceToFit(100, 75, 1.6, 0.7);
    expect(100 / d).toBeCloseTo(0.7 * Math.sin((75 * Math.PI) / 360), 5);
  });

  test('fit-to-bounds looks at the middle of the cloud so it fills about 70%', () => {
    const f = fitCamera({ points: pts, fov: 75, aspect: 1360 / 850 });
    expect(f.lookAt).toEqual({ x: 0, y: 25, z: -25 });
    const radius = boundingSphere(pts).radius;
    const share = radius / (f.distance * Math.sin((75 * Math.PI) / 360));
    expect(share).toBeGreaterThan(0.6);
    expect(share).toBeLessThanOrEqual(0.71);
    const away = Math.hypot(f.position.x - f.lookAt.x, f.position.y - f.lookAt.y, f.position.z - f.lookAt.z);
    expect(away).toBeCloseTo(f.distance, 5);
    expect(fitCamera({ points: [{ x: 0, y: 0, z: 0 }], fov: 75, aspect: 1 }).distance).toBeGreaterThanOrEqual(80);
  });

  test('coreShare frames the main cloud and ignores a far stray node', () => {
    const cloud = Array.from({ length: 20 }, (_, i) => ({ x: (i % 5) * 10, y: Math.floor(i / 5) * 10, z: 0 }));
    const stray = { x: 5000, y: 0, z: 0 };
    const all = fitCamera({ points: [...cloud, stray], fov: 75, aspect: 1, minDistance: 0 });
    const core = fitCamera({ points: [...cloud, stray], fov: 75, aspect: 1, minDistance: 0, coreShare: 0.9 });
    expect(core.distance).toBeLessThan(all.distance / 10);
    expect(core.lookAt.x).toBeLessThan(100);
    // Too few points to tell a stray from the cloud: unchanged.
    expect(fitCamera({ points: cloud.slice(0, 5), fov: 75, aspect: 1, coreShare: 0.5 })).toEqual(
      fitCamera({ points: cloud.slice(0, 5), fov: 75, aspect: 1 })
    );
  });

  const base = { fov: 75, width: 1360, height: 850 };
  const near = { x: 10, y: 0, z: 0, weight: 0.5 };

  test('fly-to distance frames the node with its neighbours, within a minimum and maximum', () => {
    const lone = flyToFraming({ ...base, node: { x: 50, y: 0, z: 0, weight: 0.5 } });
    expect(lone.distance).toBeGreaterThanOrEqual(8 * nodeRadius(0.5)); // several radii, never inside the sphere
    const crowd = flyToFraming({ ...base, node: { x: 0, y: 0, z: 0, weight: 0.5 }, neighbours: [{ x: 120, y: 0, z: 0, weight: 0.3 }, near] });
    expect(crowd.distance).toBeGreaterThan(lone.distance);
    const far = flyToFraming({ ...base, node: { x: 0, y: 0, z: 0, weight: 0.5 }, neighbours: [{ x: 5000, y: 0, z: 0, weight: 0.3 }] });
    expect(far.distance).toBe(300); // capped
    const heavy = flyToFraming({ ...base, node: { x: 0, y: 0, z: 0, weight: 1 } });
    expect(heavy.distance).toBeGreaterThan(lone.distance);
  });

  test('fly-to looks past the node so it sits in the area the detail panel leaves free', () => {
    const node = { x: 0, y: 0, z: 0, weight: 0.5 };
    const flat = flyToFraming({ ...base, node, direction: { x: 0, y: 0, z: 1 } });
    expect(flat.lookAt).toEqual({ x: 0, y: 0, z: 0 });
    const withPanel = flyToFraming({ ...base, node, rightInset: 372, direction: { x: 0, y: 0, z: 1 } });
    // Camera on +z looking down -z: screen-right is +x. Looking right of the node puts it left of centre.
    expect(withPanel.lookAt.x).toBeGreaterThan(0);
    expect(withPanel.lookAt.y).toBeCloseTo(0, 6);
    const worldPerPx = (2 * withPanel.distance * Math.tan((75 * Math.PI) / 360)) / 850;
    expect(withPanel.lookAt.x).toBeCloseTo(186 * worldPerPx, 4);
    expect(withPanel.position.z).toBeCloseTo(withPanel.distance, 5);
    const sheet = flyToFraming({ ...base, node, bottomInset: 340, direction: { x: 0, y: 0, z: 1 } });
    expect(sheet.lookAt.y).toBeLessThan(0); // looking below the node: it sits in the upper part
    const straightDown = flyToFraming({ ...base, node, rightInset: 100, direction: { x: 0, y: 1, z: 0 } });
    expect(Number.isFinite(straightDown.lookAt.x)).toBe(true);
  });

  test('re-frame only when the visible set changed substantially', () => {
    const a = new Set(['1', '2', '3', '4', '5', '6', '7', '8']);
    expect(visibleSetChanged(a, new Set(a))).toBe(false);
    expect(visibleSetChanged(a, new Set([...a, '9']))).toBe(false); // a refetch adding one node
    expect(visibleSetChanged(a, new Set(['1', '2', '3', '4']))).toBe(true); // a filter hid half
    expect(visibleSetChanged(null, a)).toBe(true);
    expect(visibleSetChanged(new Set(), new Set())).toBe(false);
  });

  test('palettes with identical colours are equal (no scene rebuild)', () => {
    expect(paletteEqual({ a: '#fff', b: '#000' }, { a: '#fff', b: '#000' })).toBe(true);
    expect(paletteEqual({ a: '#fff' }, { a: '#eee' })).toBe(false);
    expect(paletteEqual(null, { a: 1 })).toBe(false);
  });
});

describe('connection strength', () => {
  test('relevanceLabel uses the exported thresholds', () => {
    expect([STRONG_RELEVANCE, MODERATE_RELEVANCE]).toEqual([0.3, 0.22]);
    expect(relevanceLabel(1)).toBe('Strong');
    expect(relevanceLabel(0.3)).toBe('Strong');
    expect(relevanceLabel(0.29)).toBe('Moderate');
    expect(relevanceLabel(0.22)).toBe('Moderate');
    expect(relevanceLabel(0.21)).toBe('Weak');
    expect(relevanceLabel(undefined)).toBe('Weak');
  });

  test('edgeVisual grows with relevance and tolerates unknown values', () => {
    expect(edgeVisual(1).opacity).toBeGreaterThan(edgeVisual(0.1).opacity);
    expect(edgeVisual(1).width).toBeGreaterThan(edgeVisual(0.1).width);
    expect(edgeVisual(5)).toEqual(edgeVisual(1));
    expect(edgeVisual(undefined)).toEqual(edgeVisual(0.5));
  });

  test('filterLinksByMinRelevance keeps unknown relevance and uses weight for similar links', () => {
    const links = [
      { id: 'a', kind: 'edge', relevance: 0.1 },
      { id: 'b', kind: 'edge', relevance: 0.6 },
      { id: 'c', kind: 'edge' },
      { id: 'd', kind: 'similar', weight: 0.2 },
      { id: 'e', kind: 'similar', weight: 0.9, relevance: 0.9 },
    ];
    const ids = (min) => filterLinksByMinRelevance(links, min).map((l) => l.id);
    expect(ids(0)).toEqual(['a', 'b', 'c', 'd', 'e']);
    expect(ids(0.5)).toEqual(['b', 'c', 'e']);
    expect(ids(0.95)).toEqual(['c']);
  });

  test('shapeGraph carries relevance and similarity', () => {
    const g = shapeGraph({
      nodes: [{ id: 'a' }, { id: 'b' }],
      links: [{ source: 'a', target: 'b', kind: 'edge', relevance: 0.4, similarity: null }],
    });
    expect(g.links[0].relevance).toBe(0.4);
    expect(g.links[0].similarity).toBeUndefined();
  });
});

describe('mergeGraph', () => {
  const node = (id, extra = {}) => ({ id, namespace: 'domain', type: 'fact', label: id, summary: '', weight: 0.5, evidence: 1, active: true, ...extra });
  const g = (nodes, links = []) => ({ nodes, links: links.map(([source, target], i) => ({ id: `l${i}`, source, target, kind: 'edge' })) });
  const base = () => {
    const first = mergeGraph(null, g([node('a', { x: 1, y: 1, z: 1 }), node('b', { x: 2, y: 2, z: 2 })], [['a', 'b']]), 0);
    first.nodes[0].x = 50; // the layout moved them
    first.nodes[0].y = 60;
    first.nodes[0].z = 70;
    first.nodes[1].x = 52;
    first.nodes[1].y = 62;
    first.nodes[1].z = 72;
    return first;
  };

  test('the first load marks nothing; existing nodes keep identity and live position', () => {
    const first = base();
    expect(first.nodes.some((n) => n.bornAt)).toBe(false);
    const [a, b] = first.nodes;
    const next = mergeGraph(first, g([node('a'), node('b'), node('c')], [['a', 'b'], ['a', 'c']]), 1000);
    expect(next.nodes[0]).toBe(a);
    expect(next.nodes[1]).toBe(b);
    expect([a.x, a.y, a.z]).toEqual([50, 60, 70]);
  });

  test('a new node is marked born and placed near the average of its placed neighbours', () => {
    const first = base();
    const next = mergeGraph(first, g([node('a'), node('b'), node('c', { x: -900, y: -900, z: -900 })], [['a', 'b'], ['a', 'c'], ['b', 'c']]), 1000);
    const c = next.nodes.find((n) => n.id === 'c');
    expect(c.bornAt).toBe(1000);
    expect(next.delta).toEqual({ added: 1, removed: 0 });
    expect(Math.abs(c.x - 51)).toBeLessThanOrEqual(8);
    expect(Math.abs(c.y - 61)).toBeLessThanOrEqual(8);
    expect(Math.abs(c.z - 71)).toBeLessThanOrEqual(8);
    expect(c.sx).toBe(-900); // the semantic anchor stays the server's
  });

  test('a new node without placed neighbours keeps the server position', () => {
    const next = mergeGraph(base(), g([node('a'), node('b'), node('d', { x: 5, y: 6, z: 7 })], [['a', 'b']]), 1000);
    const d = next.nodes.find((n) => n.id === 'd');
    expect([d.x, d.y, d.z]).toEqual([5, 6, 7]);
    expect(d.bornAt).toBe(1000);
  });

  test('a removed node lingers with goneAt, then is dropped', () => {
    const first = base();
    const mid = mergeGraph(first, g([node('a')]), 1000);
    expect(mid.nodes.map((n) => n.id)).toEqual(['a', 'b']);
    expect(mid.nodes[1].goneAt).toBe(1000);
    expect(mid.delta).toEqual({ added: 0, removed: 1 });
    const still = mergeGraph(mid, g([node('a')]), 1000 + GONE_MS - 1);
    expect(still.nodes.map((n) => n.id)).toEqual(['a', 'b']);
    const done = mergeGraph(still, g([node('a')]), 1000 + GONE_MS);
    expect(done.nodes.map((n) => n.id)).toEqual(['a']);
  });

  test('does not mutate the previous graph object, its arrays or its links', () => {
    const first = base();
    const nodesBefore = [...first.nodes];
    const linksBefore = [...first.links];
    const link0 = { ...first.links[0] };
    mergeGraph(first, g([node('a'), node('c')], [['a', 'c']]), 1000);
    expect(first.nodes).toEqual(nodesBefore);
    first.nodes.forEach((n, i) => expect(n).toBe(nodesBefore[i]));
    expect(first.links).toEqual(linksBefore);
    expect(first.links[0]).toEqual(link0);
  });

  test('returns prev when nothing changed, and without live nothing is marked', () => {
    const first = base();
    expect(mergeGraph(first, g([node('a'), node('b')], [['a', 'b']]), 5)).toBe(first);
    const filtered = mergeGraph(first, g([node('a')]), 5, { live: false });
    expect(filtered.nodes.map((n) => n.id)).toEqual(['a']);
    expect(filtered.nodes[0].goneAt).toBeUndefined();
    const shown = mergeGraph(filtered, g([node('a'), node('z')]), 6, { live: false });
    expect(shown.nodes[1].bornAt).toBeUndefined();
  });

  test('a node that comes back while fading is revived', () => {
    const mid = mergeGraph(base(), g([node('a')]), 1000);
    const back = mergeGraph(mid, g([node('a'), node('b')], [['a', 'b']]), 1100);
    expect(back.nodes[1].goneAt).toBeUndefined();
  });

  test('lifeScale pulses new nodes, shrinks removed ones, and is steady at rest', () => {
    expect(lifeScale({}, 0).active).toBe(false);
    expect(lifeScale({ bornAt: 0 }, 100).active).toBe(true);
    expect(lifeScale({ bornAt: 0 }, BORN_MS).active).toBe(false);
    expect(lifeScale({ goneAt: 0 }, GONE_MS / 2).core).toBeCloseTo(0.5);
    expect(lifeScale({ bornAt: 0 }, 1000, true).core).toBe(1); // reduced motion: no pulse or grow
    expect(lifeScale({ goneAt: 0 }, 100, true).core).toBe(1);
  });

  test('deltaMessage', () => {
    expect(deltaMessage({ added: 3, removed: 1 })).toBe('+3 new, -1 removed');
    expect(deltaMessage({ added: 0, removed: 2 })).toBe('-2 removed');
    expect(deltaMessage({ added: 0, removed: 0 })).toBe('');
    expect(deltaMessage(undefined)).toBe('');
  });
});

describe('episodes preference', () => {
  const store = (initial) => {
    const data = { ...initial };
    return { getItem: (k) => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); }, data };
  };

  test('off by default, remembered when written', () => {
    const s = store({});
    expect(readShowEpisodes(s)).toBe(false);
    writeShowEpisodes(true, s);
    expect(s.data[EPISODES_KEY]).toBe('true');
    expect(readShowEpisodes(s)).toBe(true);
    writeShowEpisodes(false, s);
    expect(readShowEpisodes(s)).toBe(false);
  });

  test('a throwing storage never throws and reads as off', () => {
    const bad = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
    expect(readShowEpisodes(bad)).toBe(false);
    expect(() => writeShowEpisodes(true, bad)).not.toThrow();
    expect(readShowEpisodes(null)).toBe(false);
  });

  test('graph params carry the flag', () => {
    expect(brainGraphParams(true).include_episodes).toBe(true);
    expect(brainGraphParams(undefined).include_episodes).toBe(false);
  });

  test('episodes get their own colour', () => {
    const palette = { persona: '#c084fc', episode: '#fb923c', muted: '#999999' };
    expect(typeColor('persona', 'episode', palette)).toBe('#fb923c');
    expect(typeColor('persona', 'trait', palette)).not.toBe('#fb923c');
  });
});

describe('selectionAfterMerge', () => {
  test('keeps a selection that is still on the map', () => {
    expect(selectionAfterMerge('a', [{ id: 'a' }, { id: 'b' }])).toBe('a');
  });
  test('clears it when the node is gone or fading out', () => {
    expect(selectionAfterMerge('a', [{ id: 'b' }])).toBeNull();
    expect(selectionAfterMerge('a', [{ id: 'a', goneAt: 5 }])).toBeNull();
    expect(selectionAfterMerge(null, [{ id: 'a' }])).toBeNull();
  });
});


// ---------------------------------------------------------------- entities

describe('entities on the map', () => {
  const ent = (id, kind, extra = {}) => ({ id, namespace: 'domain', type: 'entity', kind, label: id, weight: 0.5, active: true, ...extra });
  const note = (id, type, relevance, extra = {}) => ({ id, label: id, namespace: 'domain', type, kind: 'edge', relation: 'ABOUT', direction: 'in', relevance, ...extra });

  it('keeps the kind of an entity and ignores a bad one', () => {
    expect(normalizeNode({ id: 'a', type: 'entity', kind: 'person' }).kind).toBe('person');
    expect(normalizeNode({ id: 'a', type: 'fact', kind: 7 }).kind).toBeUndefined();
  });

  it('keys entities by kind and everything else by type', () => {
    expect(nodeTypeKey(ent('a', 'person'))).toBe('entity:person');
    expect(nodeTypeKey({ type: 'entity' })).toBe('entity:other');
    expect(nodeTypeKey({ type: 'fact' })).toBe('fact');
    expect(typeLabel('entity:person')).toBe('Entity: person');
    expect(typeLabel('fact')).toBe('Fact');
  });

  it('counts and hides entities per kind', () => {
    const graph = shapeGraph({
      nodes: [ent('p1', 'person'), ent('p2', 'person'), ent('s1', 'system'), { id: 'f', namespace: 'domain', type: 'fact', label: 'f' }],
      links: [],
      stats: { by_type: { entity: 3, fact: 1 } },
    });
    const counts = typeCounts(graph.nodes, graph.stats);
    expect(counts.find((c) => c.type === 'entity:person').count).toBe(2);
    expect(counts.find((c) => c.type === 'entity:system').count).toBe(1);
    expect(counts.find((c) => c.type === 'fact').count).toBe(1);
    const filtered = filterGraph(graph, { ...DEFAULT_FILTERS, hiddenTypes: ['entity:person'] });
    expect(filtered.nodes.map((n) => n.id).sort()).toEqual(['f', 's1']);
    const groups = groupForList(graph.nodes);
    expect(groups[0].types.map((t) => t.type)).toEqual(['entity:person', 'entity:system', 'fact']);
  });

  it('colours entities from their own token, shaded by kind, and falls back without one', () => {
    const palette = { domain: '#7aa2ff', entity: '#f472b6', muted: '#999999' };
    const person = typeColor('domain', 'entity:person', palette);
    const project = typeColor('domain', 'entity:project', palette);
    expect(person).toMatch(/^hsl\(/);
    expect(person).not.toBe(project);
    expect(person).not.toBe(typeColor('domain', 'fact', palette));
    expect(typeColor('domain', 'entity:person', { domain: '#7aa2ff' })).toMatch(/^hsl\(/);
    expect(ENTITY_KINDS).toContain('organisation');
    const el = document.createElement('div');
    el.style.setProperty('--sp-brain-entity', '#010203');
    expect(readBrainPalette(el, 'dark').entity).toBeTruthy();
  });

  it('lists the notes about an entity grouped by type, strongest first', () => {
    const neighbors = [
      note('weak', 'fact', 0.1),
      note('strong', 'fact', 0.34),
      note('mid', 'concept', 0.25),
      note('tp', 'fact', 0.4, { namespace: 'persona' }),
      { ...note('other', 'fact', 0.9), relation: 'RELATES_TO' }, // not a note about it
      { ...note('out', 'fact', 0.9), direction: 'out' },
    ];
    const groups = entityNoteGroups(neighbors);
    expect(groups.map((g) => g.notes.map((n) => n.id))).toEqual([['tp'], ['strong', 'weak'], ['mid']]);
    expect(groups[0].label).toContain('about a person');
    // the strength slider applies to the list
    expect(entityNoteGroups(neighbors, 0.3).map((g) => g.notes.map((n) => n.id))).toEqual([['tp'], ['strong']]);
    expect(entityNoteGroups(undefined)).toEqual([]);
  });

  it('applies the strength slider to the detail neighbours (unknown strength stays)', () => {
    const list = [{ id: 'a', relevance: 0.1 }, { id: 'b', relevance: 0.31 }, { id: 'c' }];
    expect(filterNeighboursByMinRelevance(list, 0)).toBe(list);
    expect(filterNeighboursByMinRelevance(list, 0.3).map((n) => n.id)).toEqual(['b', 'c']);
  });

  it('says that forgetting an entity keeps its notes', () => {
    expect(forgetMessage({ type: 'entity', label: 'Sparky' })).toMatch(/notes themselves stay/);
    expect(forgetMessage({ type: 'fact', label: 'X' })).toBe('Sparky will forget "X". This can\'t be undone.');
    expect(forgetMessage(null)).toBe('');
  });

  it('labels computed (similar) links on the same scale as stored edges', () => {
    // the API now sends relevance = cosine x 0.39: a 0.62 cosine is Moderate, a 0.95 one Strong
    expect(relevanceLabel(0.62 * 0.387)).toBe('Moderate');
    expect(relevanceLabel(0.95 * 0.387)).toBe('Strong');
    expect(relevanceLabel(0.55 * 0.387)).toBe('Weak');
  });
});
