import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, useMediaQuery } from '@mui/material';
import { useTheme } from '@mui/material/styles';
import BrainGraph3D, { GraphBoundary } from '../components/brain/BrainGraph3D';
import BrainControls from '../components/brain/BrainControls';
import BrainLegend from '../components/brain/BrainLegend';
import { ChangeToast, LiveIndicator } from '../components/brain/BrainLive';
import BrainListView from '../components/brain/BrainListView';
import BrainDetailPanel from '../components/brain/BrainDetailPanel';
import OutsideViewSection from '../components/brain/OutsideViewSection';
import GroundingSection from '../components/brain/GroundingSection';
import { BrainEmpty, BrainError, BrainSkeleton, TruncatedNotice } from '../components/brain/BrainStates';
import { useBrainGraph } from '../query/hooks/useBrain';
import {
  GONE_MS,
  buildAdjacency,
  deltaMessage,
  filterGraph,
  filterLinksByMinRelevance,
  highlightSet,
  isWebGLAvailable,
  mergeGraph,
  selectionAfterMerge,
  namespaceCounts,
  nodeTypeKey,
  paletteEqual,
  readBrainPalette,
  readFilters,
  readLegendOpen,
  readShowDocuments,
  readShowEpisodes,
  reconcileGraph,
  searchNodes,
  shapeGraph,
  topLabelIds,
  typeCounts,
  writeFilters,
  writeLegendOpen,
  writeShowDocuments,
  writeShowEpisodes,
  KNOWN_TYPES,
  ENTITY_KINDS,
} from '../utils/brain';

/**
 * Brain: an interactive 3D map of everything Sparky knows. Rendered inside the app shell (App.js),
 * lazy-loaded so three.js is a separate chunk. Falls back to an accessible list without WebGL.
 */
/** Width the detail panel covers on wide screens (360px plus its 12px margin). */
const PANEL_WIDTH = 372;
/** How long the "+3 new" notice stays (ms). */
const TOAST_MS = 4000;

function Brain({ socketUp = true }) {
  const theme = useTheme();
  const isNarrow = useMediaQuery(theme.breakpoints.down('sm'));
  const isSmallScreen = useMediaQuery(theme.breakpoints.down('lg'));
  const mode = theme.palette.mode;
  const [showEpisodes, setShowEpisodes] = useState(readShowEpisodes);
  useEffect(() => writeShowEpisodes(showEpisodes), [showEpisodes]);
  const [showDocuments, setShowDocuments] = useState(readShowDocuments);
  useEffect(() => writeShowDocuments(showDocuments), [showDocuments]);
  // Legend: the user's choice wins; without one it starts closed on small screens and open on large ones.
  const [legendChoice, setLegendChoice] = useState(readLegendOpen);
  const legendOpen = legendChoice === null ? !isSmallScreen : legendChoice;
  const toggleLegend = () => {
    setLegendChoice(!legendOpen);
    writeLegendOpen(!legendOpen);
  };
  const { data, isPending, isError, error, refetch } = useBrainGraph({ includeEpisodes: showEpisodes, includeDocuments: showDocuments, socketUp });

  const graph = useMemo(() => shapeGraph(data), [data]);
  const [filters, setFilters] = useState(readFilters);
  useEffect(() => writeFilters(filters), [filters]);
  // Hiding weak links is client-side only: nothing is refetched and no node moves.
  const [minRelevance, setMinRelevance] = useState(0);
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState(null);
  const [hoverId, setHoverId] = useState(null);
  const [webglOk] = useState(isWebGLAvailable);
  const [renderFailed, setRenderFailed] = useState(false);
  const graphRef = useRef(null);

  // Colours come from the live --sp-* variables. They are read in a layout effect, once the theme's CSS has
  // been applied, and again when the theme changes; an identical re-read keeps the same object, so the
  // three.js scene is not rebuilt for nothing (the first read is also the fallback tokens' own values).
  const [palette, setPalette] = useState(() => readBrainPalette(document.documentElement, mode));
  useLayoutEffect(() => {
    const next = readBrainPalette(document.documentElement, mode);
    setPalette((prev) => (paletteEqual(prev, next) ? prev : next));
  }, [mode, theme.palette.primary.main]);

  const filtered = useMemo(() => {
    const f = filterGraph(graph, filters);
    return { nodes: f.nodes, links: filterLinksByMinRelevance(f.links, minRelevance) };
  }, [graph, filters, minRelevance]);
  // Node objects persist across refetches and filter changes so the simulation does not restart.
  // Reconciling mutates the reused node objects, so it happens in an effect, never while rendering; the
  // first value is built from nothing (pure) and the effect keeps it current. `visualVersion` changes when
  // a node's look (weight, type, active, label) changed in place, which tells the renderer to restyle.
  const [graphData, setGraphData] = useState(() => reconcileGraph(null, filtered));
  const [visualVersion, setVisualVersion] = useState(0);
  const graphDataRef = useRef(graphData);
  const lastDataRef = useRef({ graph: null, episodes: undefined, documents: undefined });
  const [sweep, setSweep] = useState(0);
  const [toast, setToast] = useState('');
  const episodesOfData = data ? data.include_episodes : undefined;
  const documentsOfData = data ? data.include_documents : undefined;
  // A refetch of the same data (a live update) marks new and removed nodes and merges them into the scene;
  // a filter change, the episodes switch or the first load only reconciles. `sweep` re-runs the merge once the
  // removed nodes have faded, to drop them.
  useEffect(() => {
    const last = lastDataRef.current;
    const live = last.graph !== null && last.graph !== graph && last.episodes === episodesOfData && last.documents === documentsOfData;
    lastDataRef.current = { graph, episodes: episodesOfData, documents: documentsOfData };
    const next = mergeGraph(graphDataRef.current, filtered, Date.now(), { live });
    graphDataRef.current = next;
    setGraphData(next);
    setVisualVersion(next.visualVersion);
    setSelectedId((id) => selectionAfterMerge(id, next.nodes));
    const message = deltaMessage(next.delta);
    if (message) setToast(message);
    if (!next.nodes.some((n) => n.goneAt)) return undefined;
    const t = setTimeout(() => setSweep((n) => n + 1), GONE_MS + 50);
    return () => clearTimeout(t);
  }, [filtered, graph, episodesOfData, documentsOfData, sweep]);
  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(''), TOAST_MS);
    return () => clearTimeout(t);
  }, [toast]);

  const adjacency = useMemo(() => buildAdjacency(filtered.links), [filtered.links]);
  const matches = useMemo(() => searchNodes(filtered.nodes, query), [filtered.nodes, query]);
  const highlight = useMemo(
    () => highlightSet({ hoverId, selectedId, matches, adjacency }),
    [hoverId, selectedId, matches, adjacency]
  );
  const searching = !hoverId && matches.length > 0;
  const topIds = useMemo(() => topLabelIds(filtered.nodes), [filtered.nodes]);
  const types = useMemo(() => typeCounts(graph.nodes, graph.stats), [graph]);
  const nsCounts = useMemo(() => namespaceCounts(graph.nodes, graph.stats), [graph]);
  const typesByNamespace = useMemo(() => {
    const out = {};
    graph.nodes.forEach((n) => {
      if (!out[n.namespace]) out[n.namespace] = new Set();
      out[n.namespace].add(nodeTypeKey(n));
    });
    const ordered = {};
    Object.keys(out).forEach((ns) => {
      const known = (KNOWN_TYPES[ns] || []).flatMap((t) => (t === 'entity' ? ENTITY_KINDS.map((k) => `entity:${k}`) : [t]));
      ordered[ns] = Array.from(out[ns]).sort((a, b) => {
        const ia = known.indexOf(a);
        const ib = known.indexOf(b);
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
      });
    });
    return ordered;
  }, [graph]);

  const showList = filters.listView || !webglOk || renderFailed;

  const select = useCallback((id) => setSelectedId(id), []);
  const selectAndFly = useCallback(
    (id) => {
      setSelectedId(id);
      if (graphRef.current) graphRef.current.flyTo(id);
    },
    []
  );
  const submitSearch = () => {
    if (matches.length) selectAndFly(matches[0].id);
  };

  // Esc clears the selection.
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape' && !e.defaultPrevented) setSelectedId(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const shownCount = typeof graph.stats.nodes === 'number' ? graph.stats.nodes : graph.nodes.length;
  const empty = !isPending && !isError && graph.nodes.length === 0;
  const hasData = !isPending && !isError && graph.nodes.length > 0;
  const ariaLabel = `Interactive 3D map of ${filtered.nodes.length} things Sparky knows. Use List view for an accessible version.`;

  const panelSx = isNarrow
    ? { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '60%', borderRadius: '14px 14px 0 0', zIndex: 3 }
    : { position: 'absolute', top: 12, right: 12, bottom: 12, width: 360, borderRadius: '14px', zIndex: 3 };

  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflowY: 'auto' }}>
      {hasData && (
        <BrainControls
          query={query}
          onQueryChange={setQuery}
          onSubmitSearch={submitSearch}
          matchCount={matches.length}
          filters={filters}
          onFiltersChange={setFilters}
          nsCounts={nsCounts}
          types={types}
          palette={palette}
          listView={showList}
          canUseGraph={webglOk && !renderFailed}
          onToggleList={() => setFilters((f) => ({ ...f, listView: !f.listView }))}
          onResetView={() => graphRef.current && graphRef.current.resetView()}
          showEpisodes={showEpisodes}
          onShowEpisodesChange={setShowEpisodes}
          showDocuments={showDocuments}
          onShowDocumentsChange={setShowDocuments}
          status={
            <>
              <ChangeToast message={toast} />
              <LiveIndicator socketUp={socketUp} />
            </>
          }
          minRelevance={minRelevance}
          onMinRelevanceChange={setMinRelevance}
        />
      )}
      {hasData && !webglOk && (
        <Alert severity="info" sx={{ borderRadius: 0 }}>
          The 3D view needs WebGL, which is not available here. Showing the list instead.
        </Alert>
      )}
      {hasData && graph.stats.truncated && <TruncatedNotice shown={shownCount} total={graph.stats.total_in_scope} />}
      {hasData && <OutsideViewSection />}
      {hasData && <GroundingSection />}

      <Box sx={{ position: 'relative', flex: 1, minHeight: 420, overflow: 'hidden' }}>
        {isPending && <BrainSkeleton />}
        {isError && <BrainError error={error} onRetry={() => refetch()} />}
        {empty && <BrainEmpty />}
        {hasData && filtered.nodes.length === 0 && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center', p: 3, color: 'text.muted', fontSize: 14, zIndex: 1, pointerEvents: 'none' }}>
            Everything is filtered out. Turn a group or type back on.
          </Box>
        )}
        {hasData && showList && (
          <BrainListView nodes={filtered.nodes} query={query} selectedId={selectedId} onSelect={select} />
        )}
        {hasData && !showList && (
          <GraphBoundary onError={() => setRenderFailed(true)}>
            <BrainGraph3D
              ref={graphRef}
              graphData={graphData}
              visualVersion={visualVersion}
              palette={palette}
              highlight={highlight}
              searching={searching}
              panelWidth={isNarrow ? 0 : PANEL_WIDTH}
              sheet={isNarrow}
              hoverId={hoverId}
              selectedId={selectedId}
              topIds={topIds}
              onSelect={select}
              onHover={setHoverId}
              ariaLabel={ariaLabel}
            />
          </GraphBoundary>
        )}
        {/* On a phone the detail sheet covers the bottom of the map, so the legend steps aside while it is open. */}
        {hasData && !showList && !(isNarrow && selectedId) && (
          <BrainLegend palette={palette} typesByNamespace={typesByNamespace} open={legendOpen} onToggle={toggleLegend} />
        )}
        {hasData && selectedId && (
          <BrainDetailPanel
            key={selectedId}
            id={selectedId}
            includeEpisodes={showEpisodes}
            includeDocuments={showDocuments}
            minRelevance={minRelevance}
            palette={palette}
            sx={panelSx}
            onClose={() => setSelectedId(null)}
            onSelectNeighbour={selectAndFly}
            onForgotten={() => setSelectedId(null)}
          />
        )}
      </Box>
    </Box>
  );
}

export default Brain;
