import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, useMediaQuery } from '@mui/material';
import { useTheme } from '@mui/material/styles';
import BrainGraph3D, { GraphBoundary } from '../components/brain/BrainGraph3D';
import BrainControls from '../components/brain/BrainControls';
import BrainLegend from '../components/brain/BrainLegend';
import BrainListView from '../components/brain/BrainListView';
import BrainDetailPanel from '../components/brain/BrainDetailPanel';
import { BrainEmpty, BrainError, BrainSkeleton, TruncatedNotice } from '../components/brain/BrainStates';
import { useBrainGraph } from '../query/hooks/useBrain';
import {
  buildAdjacency,
  filterGraph,
  highlightSet,
  isWebGLAvailable,
  namespaceCounts,
  paletteEqual,
  readBrainPalette,
  readFilters,
  reconcileGraph,
  searchNodes,
  shapeGraph,
  topLabelIds,
  typeCounts,
  writeFilters,
  KNOWN_TYPES,
} from '../utils/brain';

/**
 * Brain: an interactive 3D map of everything Sparky knows. Rendered inside the app shell (App.js),
 * lazy-loaded so three.js is a separate chunk. Falls back to an accessible list without WebGL.
 */
/** Width the detail panel covers on wide screens (360px plus its 12px margin). */
const PANEL_WIDTH = 372;

function Brain() {
  const theme = useTheme();
  const isNarrow = useMediaQuery(theme.breakpoints.down('sm'));
  const mode = theme.palette.mode;
  const { data, isPending, isError, error, refetch } = useBrainGraph();

  const graph = useMemo(() => shapeGraph(data), [data]);
  const [filters, setFilters] = useState(readFilters);
  useEffect(() => writeFilters(filters), [filters]);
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

  const filtered = useMemo(() => filterGraph(graph, filters), [graph, filters]);
  // Node objects persist across refetches and filter changes so the simulation does not restart.
  // Reconciling mutates the reused node objects, so it happens in an effect, never while rendering; the
  // first value is built from nothing (pure) and the effect keeps it current. `visualVersion` changes when
  // a node's look (weight, type, active, label) changed in place, which tells the renderer to restyle.
  const [graphData, setGraphData] = useState(() => reconcileGraph(null, filtered));
  const [visualVersion, setVisualVersion] = useState(0);
  const graphDataRef = useRef(graphData);
  useEffect(() => {
    const next = reconcileGraph(graphDataRef.current, filtered);
    graphDataRef.current = next;
    setGraphData(next);
    setVisualVersion(next.visualVersion);
  }, [filtered]);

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
      out[n.namespace].add(n.type);
    });
    const ordered = {};
    Object.keys(out).forEach((ns) => {
      const known = KNOWN_TYPES[ns] || [];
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
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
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
        />
      )}
      {hasData && !webglOk && (
        <Alert severity="info" sx={{ borderRadius: 0 }}>
          The 3D view needs WebGL, which is not available here. Showing the list instead.
        </Alert>
      )}
      {hasData && graph.stats.truncated && <TruncatedNotice shown={shownCount} total={graph.stats.total_in_scope} />}

      <Box sx={{ position: 'relative', flex: 1, minHeight: 0 }}>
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
            {!isNarrow && (
              <Box sx={{ position: 'absolute', left: 12, bottom: 12, zIndex: 2 }}>
                <BrainLegend palette={palette} typesByNamespace={typesByNamespace} />
              </Box>
            )}
          </GraphBoundary>
        )}
        {hasData && selectedId && (
          <BrainDetailPanel
            key={selectedId}
            id={selectedId}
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
