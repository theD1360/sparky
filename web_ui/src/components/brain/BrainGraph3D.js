import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from 'react';
import * as THREE from 'three';
import ForceGraph3D from 'react-force-graph-3d';
import { Box } from '@mui/material';
import { fonts } from '../../styles/tokens';
import {
  DEFAULT_VIEW_DIRECTION,
  MAX_ALWAYS_LABELS,
  boundingSphere,
  edgeVisual,
  fitCamera,
  flyToFraming,
  haloRadius,
  labelCandidates,
  labelOpacity,
  labelSpriteScale,
  lifeScale,
  linkIsLit,
  linkRelevance,
  nodeOpacity,
  nodeRadius,
  pickLabelIds,
  prefersReducedMotion,
  truncateLabel,
  typeColor,
  nodeTypeKey,
  visibleSetChanged,
  withAlpha,
} from '../../utils/brain';

/**
 * The 3D "connection cloud". This file (and three.js with it) lives in the lazy Brain chunk.
 * The parent owns the data, filters and selection; this component only draws and reports hover/click.
 *
 * Performance notes:
 * - one shared sphere geometry, one halo texture, and one material per (colour, state), never per node;
 * - highlight/dim swaps those shared materials on existing objects, it never rebuilds the scene;
 * - label sprites are made on demand and capped (LRU); they use sizeAttenuation=false, so they keep one
 *   on-screen size at any distance, and the label set is re-picked ~7x/s from the camera (overlap, fade);
 * - camera framing (fly-to, fit-to-bounds) is plain math in utils/brain.js;
 * - rendering pauses while the tab is hidden and every GPU resource is disposed on unmount.
 */

const LABEL_CACHE_CAP = MAX_ALWAYS_LABELS + 120;
const LABEL_PX = 20; // on-screen height of a label
const LABEL_MIN_GAP_PX = 90; // anchors closer than this drop the lower-priority label
const LABEL_TICK_MS = 150;
const RESUME_ROTATE_MS = 10000;
const INTERACTION_QUIET_MS = 2500; // no automatic re-framing this soon after the user touched the camera
const SHEET_FRACTION = 0.4; // share of the height the mobile detail sheet hides

const nodeSig = (n) => `${n.namespace}|${nodeTypeKey(n)}|${n.active}|${n.weight}`;
const linkWidth = (l) => (l.kind === 'edge' ? edgeVisual(linkRelevance(l)).width : 0);
const endId = (end) => (end && typeof end === 'object' ? end.id : end);

/** Soft round alpha mask for the glow, built from bytes (a mask, not a colour). */
function makeHaloTexture() {
  const size = 64;
  const data = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const d = Math.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5) / (size / 2);
      const a = Math.max(0, 1 - d);
      const i = (y * size + x) * 4;
      data[i] = 255;
      data[i + 1] = 255;
      data[i + 2] = 255;
      data[i + 3] = Math.round(255 * a * a);
    }
  }
  const tex = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  tex.needsUpdate = true;
  return tex;
}

/** Shared three.js resources for one palette. Disposed as a unit. */
function createKit(palette) {
  const sphere = new THREE.SphereGeometry(1, 16, 12);
  // Entities (the things notes are about) are diamonds, so they read as hubs, not as notes.
  const diamond = new THREE.OctahedronGeometry(1.3, 0);
  // Documents (files the user gave Sparky) are cubes: not learned, so neither a note-sphere nor an entity-diamond.
  const cube = new THREE.BoxGeometry(1.5, 1.5, 1.5);
  const haloTexture = makeHaloTexture();
  const mats = new Map();
  const labels = new Map(); // node id -> { sprite, texture, material, group }

  const getMats = (color, state) => {
    const key = `${color}|${state}`;
    let m = mats.get(key);
    if (!m) {
      const pending = state === 'pending' || state === 'pendingDim';
      const dim = state === 'dim' || state === 'pendingDim';
      const core = new THREE.MeshBasicMaterial({
        color,
        transparent: pending || dim,
        opacity: nodeOpacity(state),
        wireframe: pending,
        depthWrite: !(pending || dim),
      });
      const halo = new THREE.SpriteMaterial({
        map: haloTexture,
        color,
        transparent: true,
        opacity: dim || pending ? 0 : 0.35,
        depthWrite: false,
      });
      m = { core, halo };
      mats.set(key, m);
    }
    return m;
  };

  const makeLabel = (node, text) => {
    const scale = 3;
    const fontPx = 12 * scale;
    const padX = 7 * scale;
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    const font = `500 ${fontPx}px ${fonts.sans}`;
    if (ctx) ctx.font = font;
    const width = Math.ceil((ctx ? ctx.measureText(text).width : text.length * fontPx * 0.55) + padX * 2);
    const height = LABEL_PX * scale;
    canvas.width = width;
    canvas.height = height;
    if (ctx) {
      // A soft translucent plate from the paper token, not a solid slab.
      ctx.globalAlpha = 0.55;
      ctx.fillStyle = palette.bgPaper;
      const rad = height / 2;
      ctx.beginPath();
      ctx.moveTo(rad, 0);
      ctx.arcTo(width, 0, width, height, rad);
      ctx.arcTo(width, height, 0, height, rad);
      ctx.arcTo(0, height, 0, 0, rad);
      ctx.arcTo(0, 0, width, 0, rad);
      ctx.closePath();
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.font = font;
      ctx.textBaseline = 'middle';
      ctx.fillStyle = palette.text;
      ctx.fillText(text, padX, height / 2 + scale * 0.5);
    }
    const texture = new THREE.CanvasTexture(canvas);
    const material = new THREE.SpriteMaterial({
      map: texture,
      transparent: true,
      depthWrite: false,
      depthTest: false,
      sizeAttenuation: false,
    });
    const sprite = new THREE.Sprite(material);
    sprite.center.set(0.5, 0); // sits on top of the node
    sprite.userData.aspect = width / height;
    sprite.renderOrder = 10;
    return { sprite, texture, material, text };
  };

  const dropLabel = (id) => {
    const l = labels.get(id);
    if (!l) return;
    if (l.group) {
      l.group.remove(l.sprite);
      if (l.group.userData) l.group.userData.label = null;
    }
    l.texture.dispose();
    l.material.dispose();
    labels.delete(id);
  };

  /** Label sprite for a node, created on demand; evicts the oldest non-protected label past the cap. */
  const getLabel = (node, group, protectedIds) => {
    const text = truncateLabel(node.label);
    let l = labels.get(node.id);
    if (l && l.text !== text) {
      dropLabel(node.id);
      l = null;
    }
    if (l) {
      labels.delete(node.id); // refresh LRU order
      labels.set(node.id, l);
      return l.sprite;
    }
    l = makeLabel(node, text);
    l.group = group;
    labels.set(node.id, l);
    group.add(l.sprite);
    group.userData.label = l.sprite;
    if (labels.size > LABEL_CACHE_CAP) {
      for (const id of labels.keys()) {
        if (!protectedIds.has(id) && id !== node.id) {
          dropLabel(id);
          break;
        }
      }
    }
    return l.sprite;
  };

  const dispose = () => {
    Array.from(labels.keys()).forEach(dropLabel);
    mats.forEach((m) => {
      m.core.dispose();
      m.halo.dispose();
    });
    mats.clear();
    sphere.dispose();
    diamond.dispose();
    cube.dispose();
    haloTexture.dispose();
  };

  const geometryFor = (node) => (node.type === 'entity' ? diamond : node.type === 'document' ? cube : sphere);
  return { sphere, diamond, cube, geometryFor, getMats, getLabel, dropLabel, dispose };
}

/** A weak pull towards each node's semantic (API) position, so the layout keeps its meaning. */
function makeAnchorForce(strength) {
  let nodes = [];
  const force = (alpha) => {
    for (let i = 0; i < nodes.length; i += 1) {
      const n = nodes[i];
      if (typeof n.sx !== 'number') continue; // eslint-disable-line no-continue
      n.vx += (n.sx - n.x) * strength * alpha;
      n.vy += (n.sy - n.y) * strength * alpha;
      n.vz += (n.sz - n.z) * strength * alpha;
    }
  };
  force.initialize = (ns) => {
    nodes = ns;
  };
  return force;
}

const BrainGraph3D = forwardRef(function BrainGraph3D(
  {
    graphData,
    visualVersion = 0,
    palette,
    highlight,
    searching = false,
    hoverId,
    selectedId,
    topIds,
    panelWidth = 0,
    sheet = false,
    onSelect,
    onHover,
    ariaLabel,
  },
  ref
) {
  const fgRef = useRef(null);
  const wrapRef = useRef(null);
  const objsRef = useRef(new Map());
  const fittedRef = useRef(false);
  const refitRef = useRef(false); // the visible set changed a lot: re-frame once the layout has cooled
  const lastFitIdsRef = useRef(null);
  const interactingRef = useRef(false);
  const lastInteractionRef = useRef(0);
  const resumeTimer = useRef(null);
  const candidatesRef = useRef([]);
  const shownLabelsRef = useRef(new Set());
  const selectedRef = useRef(selectedId);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const sizeRef = useRef(size);
  const reduced = useMemo(() => prefersReducedMotion(), []);
  const ready = size.width > 0 && size.height > 0;
  sizeRef.current = size;

  useEffect(() => {
    selectedRef.current = selectedId;
  }, [selectedId]);

  const kit = useMemo(() => createKit(palette), [palette]);
  useEffect(() => () => kit.dispose(), [kit]);

  // Resize with the container.
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return undefined;
    const measure = () => setSize({ width: Math.floor(el.clientWidth), height: Math.floor(el.clientHeight) });
    measure();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
      return () => window.removeEventListener('resize', measure);
    }
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Object per node: core sphere + glow halo (+ label sprite when wanted).
  const nodeThreeObject = useCallback(
    (node) => {
      const group = new THREE.Group();
      const r = nodeRadius(node.weight);
      const color = typeColor(node.namespace, nodeTypeKey(node), palette);
      const m = kit.getMats(color, node.active ? 'on' : 'pending');
      const core = new THREE.Mesh(kit.geometryFor(node), m.core);
      core.scale.setScalar(r);
      const halo = new THREE.Sprite(m.halo);
      halo.scale.setScalar(haloRadius(r, false));
      group.add(core);
      group.add(halo);
      group.userData = { node, core, halo, color, r, label: null, sig: nodeSig(node) };
      objsRef.current.set(node.id, group);
      return group;
    },
    [kit, palette]
  );

  const camera = () => {
    const fg = fgRef.current;
    return fg && fg.camera ? fg.camera() : null;
  };

  // Re-pick which labels show, from the camera: overlap, distance fade, constant on-screen size.
  const applyLabels = useCallback(() => {
    const cam = camera();
    const { width, height } = sizeRef.current;
    if (!cam || !width || !height) return;
    const nodes = graphData.nodes;
    const anchors = new Map();
    const v = new THREE.Vector3();
    const dists = new Map();
    candidatesRef.current.forEach(({ id, force }) => {
      const g = objsRef.current.get(id);
      if (!g) return;
      const n = g.userData.node;
      if (typeof n.x !== 'number') return;
      v.set(n.x, n.y + g.userData.r, n.z);
      dists.set(id, cam.position.distanceTo(v));
      v.project(cam);
      if (v.z > 1) return; // behind the camera
      const px = (v.x * 0.5 + 0.5) * width;
      const py = (-v.y * 0.5 + 0.5) * height;
      if (!force && (px < -20 || px > width + 20 || py < -20 || py > height + 20)) return;
      anchors.set(id, { x: px, y: py });
    });
    const picked = pickLabelIds(candidatesRef.current, anchors, LABEL_MIN_GAP_PX);
    const cloud = boundingSphere(nodes);
    const centerDist = cam.position.distanceTo(new THREE.Vector3(cloud.center.x, cloud.center.y, cloud.center.z));
    const forced = new Set(candidatesRef.current.filter((c) => c.force).map((c) => c.id));
    const scaleY = labelSpriteScale(LABEL_PX, height, cam.fov);
    const protectedIds = new Set([...picked, ...topIds]);
    shownLabelsRef.current.forEach((id) => {
      if (picked.has(id)) return;
      const g = objsRef.current.get(id);
      if (g && g.userData.label) g.userData.label.visible = false;
    });
    picked.forEach((id) => {
      const g = objsRef.current.get(id);
      if (!g) return;
      const opacity = forced.has(id) ? 1 : labelOpacity(dists.get(id), centerDist, cloud.radius);
      let sprite = g.userData.label;
      if (opacity <= 0.02) {
        if (sprite) sprite.visible = false;
        return;
      }
      sprite = kit.getLabel(g.userData.node, g, protectedIds);
      sprite.visible = true;
      sprite.material.opacity = opacity;
      sprite.position.set(0, g.userData.r + 1.5, 0);
      sprite.scale.set(sprite.userData.aspect * scaleY, scaleY, 1);
    });
    shownLabelsRef.current = picked;
  }, [graphData, kit, topIds]);

  // Apply highlight/dim and the label candidates to the existing objects (no rebuild). A bumped
  // `visualVersion` means weight/type/active/label changed in place: restyle those objects too.
  useEffect(() => {
    const ids = new Set(graphData.nodes.map((n) => n.id));
    objsRef.current.forEach((_, id) => {
      if (!ids.has(id)) objsRef.current.delete(id);
    });
    objsRef.current.forEach((group, id) => {
      const u = group.userData;
      const { node, core, halo } = u;
      const sig = nodeSig(node);
      if (sig !== u.sig) {
        u.sig = sig;
        u.r = nodeRadius(node.weight);
        u.color = typeColor(node.namespace, nodeTypeKey(node), palette);
        core.geometry = kit.geometryFor(node);
        core.scale.setScalar(u.r);
      }
      const lit = !highlight || highlight.has(id);
      const state = `${node.active ? '' : 'pending'}${lit ? '' : node.active ? 'dim' : 'Dim'}` || 'on';
      const mm = kit.getMats(u.color, state);
      core.material = mm.core;
      halo.material = mm.halo;
      const emphasised = id === hoverId || id === selectedId;
      u.haloBase = haloRadius(u.r, emphasised);
      halo.scale.setScalar(u.haloBase);
    });
    candidatesRef.current = labelCandidates({
      nodes: graphData.nodes,
      topIds,
      highlight,
      hoverId,
      selectedId,
      searching,
    });
    applyLabels();
  }, [graphData, kit, palette, highlight, searching, hoverId, selectedId, topIds, visualVersion, applyLabels]);

  // New nodes pulse for a few seconds and removed ones shrink away. The loop only runs while something
  // is animating (and the browser pauses it in a hidden tab).
  useEffect(() => {
    let raf = 0;
    const step = () => {
      const now = Date.now();
      let any = false;
      graphData.nodes.forEach((n) => {
        const f = lifeScale(n, now, reduced);
        any = any || f.active;
        const g = objsRef.current.get(n.id);
        const u = g && g.userData;
        if (!u || (!f.active && !u.animated)) return;
        u.animated = f.active;
        u.core.scale.setScalar(u.r * f.core);
        u.halo.scale.setScalar((u.haloBase || haloRadius(u.r, false)) * f.halo);
      });
      raf = any ? requestAnimationFrame(step) : 0;
    };
    step();
    return () => cancelAnimationFrame(raf);
  }, [graphData, reduced]);

  // Labels follow the camera.
  useEffect(() => {
    if (!ready) return undefined;
    const t = setInterval(() => {
      if (!document.hidden) applyLabels();
    }, LABEL_TICK_MS);
    return () => clearInterval(t);
  }, [ready, applyLabels]);

  const linkLit = useCallback(
    (l) => linkIsLit(highlight, endId(l.source), endId(l.target), searching),
    [highlight, searching]
  );
  // The line's strength shows as its opacity (alpha of the colour) and, for stated relations, its width.
  const linkColor = useCallback(
    (l) =>
      linkLit(l)
        ? withAlpha(l.kind === 'similar' ? palette.borderStrong : palette.muted, edgeVisual(linkRelevance(l)).opacity)
        : palette.border,
    [linkLit, palette]
  );
  const linkParticles = useCallback((l) => (!reduced && l.kind === 'edge' && linkLit(l) ? 1 : 0), [linkLit, reduced]);

  const moveCamera = useCallback(
    ({ position, lookAt }, ms) => {
      const fg = fgRef.current;
      if (fg) fg.cameraPosition(position, lookAt, reduced ? 0 : ms);
    },
    [reduced]
  );

  /** Direction from what the camera looks at to the camera, so a fly-to keeps the current angle. */
  const currentDirection = () => {
    const fg = fgRef.current;
    const cam = camera();
    const controls = fg && fg.controls && fg.controls();
    if (!cam || !controls || !controls.target) return DEFAULT_VIEW_DIRECTION;
    const d = { x: cam.position.x - controls.target.x, y: cam.position.y - controls.target.y, z: cam.position.z - controls.target.z };
    return Math.hypot(d.x, d.y, d.z) > 1 ? d : DEFAULT_VIEW_DIRECTION;
  };

  const flyTo = useCallback(
    (id) => {
      const cam = camera();
      const node = graphData.nodes.find((n) => n.id === id);
      if (!cam || !node || typeof node.x !== 'number') return;
      const nearIds = new Set();
      graphData.links.forEach((l) => {
        const s = endId(l.source);
        const t = endId(l.target);
        if (s === id) nearIds.add(t);
        else if (t === id) nearIds.add(s);
      });
      const neighbours = graphData.nodes.filter((n) => nearIds.has(n.id));
      const { width, height } = sizeRef.current;
      moveCamera(
        flyToFraming({
          node,
          neighbours,
          fov: cam.fov,
          width,
          height,
          rightInset: panelWidth,
          bottomInset: sheet ? height * SHEET_FRACTION : 0,
          direction: currentDirection(),
        }),
        900
      );
    },
    [graphData, moveCamera, panelWidth, sheet] // eslint-disable-line react-hooks/exhaustive-deps -- currentDirection reads refs only
  );

  const fitView = useCallback(
    (ms, direction) => {
      const cam = camera();
      const { width, height } = sizeRef.current;
      if (!cam || !width || !height) return false;
      const points = graphData.nodes.map((n) => ({ x: n.x, y: n.y, z: n.z, r: nodeRadius(n.weight) }));
      if (!points.some((p) => typeof p.x === 'number')) return false;
      moveCamera(fitCamera({ points, fov: cam.fov, aspect: width / height, fill: 0.75, coreShare: 0.92, direction: direction || currentDirection() }), ms);
      lastFitIdsRef.current = new Set(graphData.nodes.map((n) => n.id));
      refitRef.current = false;
      return true;
    },
    [graphData, moveCamera] // eslint-disable-line react-hooks/exhaustive-deps -- currentDirection reads refs only
  );

  const resetView = useCallback(() => fitView(700, DEFAULT_VIEW_DIRECTION), [fitView]);

  useImperativeHandle(ref, () => ({ flyTo, resetView }), [flyTo, resetView]);

  const canAutoFit = () =>
    !selectedRef.current && !interactingRef.current && Date.now() - lastInteractionRef.current > INTERACTION_QUIET_MS;

  // Filters changed the visible set a lot: re-frame once the layout has settled (never on a plain refetch).
  useEffect(() => {
    if (!fittedRef.current) return undefined;
    const next = new Set(graphData.nodes.map((n) => n.id));
    if (!visibleSetChanged(lastFitIdsRef.current, next)) return undefined;
    refitRef.current = true;
    const t = setTimeout(() => {
      if (refitRef.current && canAutoFit()) fitView(500);
    }, 2500); // fallback when the engine never reports a stop
    return () => clearTimeout(t);
  }, [graphData, fitView]);

  // One-time engine setup: forces, pixel ratio, auto-rotate that yields to the user.
  useEffect(() => {
    const fg = fgRef.current;
    if (!ready || !fg) return undefined;
    let controls = null;
    const stopRotate = () => {
      interactingRef.current = true;
      if (controls) controls.autoRotate = false;
      clearTimeout(resumeTimer.current);
    };
    const scheduleResume = () => {
      interactingRef.current = false;
      lastInteractionRef.current = Date.now();
      clearTimeout(resumeTimer.current);
      if (reduced) return;
      resumeTimer.current = setTimeout(() => {
        if (controls && !selectedRef.current) controls.autoRotate = true;
      }, RESUME_ROTATE_MS);
    };
    try {
      // Moderate repulsion within a bounded range (clusters neither blow apart nor collapse), real edges
      // short and firm, similar links longer and weak, and a gentle pull to the semantic position.
      const charge = fg.d3Force('charge');
      if (charge) {
        charge.strength(-26);
        if (charge.distanceMax) charge.distanceMax(120);
      }
      const link = fg.d3Force('link');
      if (link) {
        link.distance((l) => (l.kind === 'similar' ? 60 : 26)).strength((l) => (l.kind === 'similar' ? 0.02 : 0.3));
      }
      fg.d3Force('anchor', makeAnchorForce(0.08));
      const renderer = fg.renderer();
      if (renderer) renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      controls = fg.controls();
      if (controls) {
        controls.enableDamping = true;
        controls.autoRotate = !reduced;
        controls.autoRotateSpeed = 0.35;
        controls.addEventListener('start', stopRotate);
        controls.addEventListener('end', scheduleResume);
      }
    } catch (e) {
      /* a missing control only costs the nicety */
    }
    return () => {
      clearTimeout(resumeTimer.current);
      if (controls) {
        controls.removeEventListener('start', stopRotate);
        controls.removeEventListener('end', scheduleResume);
      }
    };
  }, [reduced, ready]);

  // A selection stops the idle rotation; clearing it lets it come back after the idle delay.
  useEffect(() => {
    const fg = fgRef.current;
    const controls = fg && fg.controls && fg.controls();
    if (!controls || reduced) return;
    if (selectedId) controls.autoRotate = false;
  }, [selectedId, reduced]);

  // Pause rendering while the tab is hidden.
  useEffect(() => {
    const onVisibility = () => {
      const fg = fgRef.current;
      if (!fg) return;
      if (document.hidden) fg.pauseAnimation();
      else fg.resumeAnimation();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, []);

  // Free the GPU on unmount.
  useEffect(() => {
    const objs = objsRef.current;
    return () => {
      try {
        const fg = fgRef.current; // eslint-disable-line react-hooks/exhaustive-deps -- the live graph at unmount is the one to free
        if (!fg) return;
        fg.pauseAnimation();
        const scene = fg.scene();
        scene.traverse((o) => {
          if (o.geometry) o.geometry.dispose();
          if (o.material && !Array.isArray(o.material)) o.material.dispose();
        });
        const renderer = fg.renderer();
        renderer.dispose();
        if (renderer.forceContextLoss) renderer.forceContextLoss();
        if (fg._destructor) fg._destructor();
      } catch (e) {
        /* already torn down */
      }
      objs.clear();
    };
  }, []);

  // First paint: warm-up has already settled the layout, so frame it on the first tick; the engine stop
  // refines it (and applies a pending re-frame) unless the user is busy.
  const onEngineTick = useCallback(() => {
    if (!fittedRef.current && fitView(0)) fittedRef.current = true;
  }, [fitView]);
  const onEngineStop = useCallback(() => {
    if (!fittedRef.current) {
      if (fitView(0)) fittedRef.current = true;
    } else if (refitRef.current && canAutoFit()) {
      fitView(500);
    }
  }, [fitView]);

  const linkParticleColor = useCallback(() => palette.text, [palette]);
  const handleHover = useCallback(
    (n) => {
      if (wrapRef.current) wrapRef.current.style.cursor = n ? 'pointer' : 'grab';
      if (onHover) onHover(n ? n.id : null);
    },
    [onHover]
  );
  const handleBackground = useCallback(() => onSelect && onSelect(null), [onSelect]);

  const handleNodeClick = useCallback(
    (node) => {
      if (onSelect) onSelect(node.id);
      flyTo(node.id);
    },
    [onSelect, flyTo]
  );

  return (
    <Box
      ref={wrapRef}
      role="img"
      aria-label={ariaLabel}
      sx={{ position: 'absolute', inset: 0, overflow: 'hidden', bgcolor: 'background.default', '& canvas': { display: 'block', outline: 'none' } }}
    >
      {ready && (
        <ForceGraph3D
          ref={fgRef}
          width={size.width}
          height={size.height}
          graphData={graphData}
          backgroundColor={palette.bg}
          controlType="orbit"
          showNavInfo={false}
          enableNodeDrag={false}
          rendererConfig={{ antialias: true, alpha: false, powerPreference: 'high-performance' }}
          nodeLabel=""
          nodeThreeObject={nodeThreeObject}
          nodeThreeObjectExtend={false}
          linkColor={linkColor}
          linkOpacity={0.6}
          linkWidth={linkWidth}
          linkDirectionalParticles={linkParticles}
          linkDirectionalParticleWidth={1.2}
          linkDirectionalParticleSpeed={0.006}
          linkDirectionalParticleColor={linkParticleColor}
          linkLabel=""
          warmupTicks={reduced ? 120 : 70}
          cooldownTime={4000}
          d3AlphaDecay={0.05}
          d3VelocityDecay={0.4}
          onNodeHover={handleHover}
          onNodeClick={handleNodeClick}
          onBackgroundClick={handleBackground}
          onEngineTick={onEngineTick}
          onEngineStop={onEngineStop}
        />
      )}
    </Box>
  );
});

/** Falls back to the list view when WebGL fails at runtime (lost context, blocked GPU). */
export class GraphBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error) {
    if (this.props.onError) this.props.onError(error);
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

export default BrainGraph3D;
