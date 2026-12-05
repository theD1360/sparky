import {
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
