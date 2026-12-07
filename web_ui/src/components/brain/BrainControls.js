import React, { useLayoutEffect, useRef, useState } from 'react';
import { Box, Button, Chip, FormControlLabel, InputAdornment, Slider, Switch, TextField, Typography } from '@mui/material';
import { FormatListBulleted as ListIcon, Map as MapIcon, Search as SearchIcon } from '@mui/icons-material';
import { NAMESPACES, namespaceColor, typeLabel } from '../../utils/brain';

/** Height of one row of small chips; the collapsed type row is clipped to it. */
const CHIP_ROW_PX = 26;

/**
 * Type chips in one row: as many as fit, then a "+N more" chip that expands to all of them (and "Show less").
 * Chips that do not fit are hidden from sight and from the tab order, so filtering behaves as before.
 */
function TypeChips({ types, filters, onToggle }) {
  const wrapRef = useRef(null);
  const [expanded, setExpanded] = useState(false);
  const [hiddenCount, setHiddenCount] = useState(0);

  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return undefined;
    const measure = () => {
      const kids = Array.from(wrap.children);
      if (!kids.length) {
        setHiddenCount(0);
        return;
      }
      const firstTop = kids[0].offsetTop;
      setHiddenCount(kids.filter((k) => k.offsetTop > firstTop + 2).length);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [types, filters.hiddenTypes]);

  const firstHidden = types.length - hiddenCount;
  return (
    <Box role="group" aria-label="Types" sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.75 }}>
      <Box
        ref={wrapRef}
        sx={{ flex: 1, minWidth: 0, display: 'flex', flexWrap: 'wrap', gap: 0.75, overflow: 'hidden', maxHeight: expanded ? 'none' : CHIP_ROW_PX }}
      >
        {types.map(({ type, count }, i) => {
          const on = !filters.hiddenTypes.includes(type);
          return (
            <Chip
              key={type}
              clickable
              size="small"
              aria-pressed={on}
              onClick={() => onToggle(type)}
              label={`${typeLabel(type)} ${count}`}
              variant={on ? 'filled' : 'outlined'}
              sx={{ opacity: on ? 1 : 0.7, ...(!expanded && i >= firstHidden ? { visibility: 'hidden' } : {}) }}
            />
          );
        })}
      </Box>
      {(hiddenCount > 0 || expanded) && (
        <Chip
          clickable
          size="small"
          variant="outlined"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          label={expanded ? 'Show less' : `+${hiddenCount} more`}
          sx={{ flexShrink: 0 }}
        />
      )}
    </Box>
  );
}

/** Search, namespace toggles, type chips, switches, reset and the map/list toggle. `status` is the live badge. */
function BrainControls({
  query,
  onQueryChange,
  onSubmitSearch,
  matchCount,
  filters,
  onFiltersChange,
  nsCounts,
  types,
  palette,
  listView,
  canUseGraph,
  onToggleList,
  onResetView,
  showEpisodes,
  onShowEpisodesChange,
  showDocuments,
  onShowDocumentsChange,
  minRelevance,
  onMinRelevanceChange,
  status,
}) {
  const toggleNs = (id) =>
    onFiltersChange({ ...filters, namespaces: { ...filters.namespaces, [id]: filters.namespaces[id] === false } });
  const toggleType = (type) => {
    const hidden = new Set(filters.hiddenTypes);
    if (hidden.has(type)) hidden.delete(type);
    else hidden.add(type);
    onFiltersChange({ ...filters, hiddenTypes: Array.from(hidden) });
  };
  const searching = query.trim().length > 0;

  const inMapView = !listView;
  const asMap = listView && canUseGraph;
  const sw = (label, aria, checked, onChange, disabled = false) => (
    <FormControlLabel
      sx={{ m: 0 }}
      disabled={disabled}
      control={<Switch checked={checked} onChange={(e) => onChange(e.target.checked)} slotProps={{ input: { 'aria-label': aria } }} />}
      label={<Typography sx={{ fontSize: 13 }}>{label}</Typography>}
    />
  );

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, p: { xs: 1.5, sm: 2 }, borderBottom: 1, borderColor: 'border.default', flexShrink: 0 }}>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, alignItems: 'center' }}>
        <TextField
          size="small"
          type="search"
          value={query}
          placeholder="Search what Sparky knows"
          onChange={(e) => onQueryChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              onSubmitSearch();
            } else if (e.key === 'Escape' && query) {
              e.stopPropagation();
              onQueryChange('');
            }
          }}
          slotProps={{
            htmlInput: { 'aria-label': 'Search what Sparky knows' },
            input: { startAdornment: <InputAdornment position="start"><SearchIcon fontSize="small" /></InputAdornment> },
          }}
          sx={{ flex: '1 1 220px', maxWidth: 420, minWidth: 0 }}
        />
        <Typography role="status" sx={{ fontSize: 12, color: 'text.muted', minWidth: { sm: 70 } }}>
          {searching ? `${matchCount} ${matchCount === 1 ? 'match' : 'matches'}` : ''}
        </Typography>
        <Box sx={{ flex: 1 }} />
        {status}
        {inMapView && (
          <Button variant="outlined" size="small" onClick={onResetView}>
            Reset view
          </Button>
        )}
        <Button
          variant="outlined"
          size="small"
          aria-pressed={listView}
          disabled={!canUseGraph}
          onClick={onToggleList}
          startIcon={asMap ? <MapIcon /> : <ListIcon />}
        >
          {asMap ? 'Map view' : 'List view'}
        </Button>
      </Box>

      <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 2, rowGap: 0.5, alignItems: 'center' }}>
        {sw('Similar links', 'Show similarity links', filters.showSimilar, (v) => onFiltersChange({ ...filters, showSimilar: v }), listView)}
        {sw('Show episodes', 'Show episodes', showEpisodes, onShowEpisodesChange)}
        {sw('Show documents', 'Show documents', showDocuments, onShowDocumentsChange)}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flex: '1 1 260px', maxWidth: 360, minWidth: 0 }}>
          <Typography id="brain-min-strength" sx={{ fontSize: 13, whiteSpace: 'nowrap' }}>Minimum connection strength</Typography>
          <Slider
            size="small"
            min={0}
            max={1}
            step={0.05}
            value={minRelevance}
            onChange={(_, v) => onMinRelevanceChange(v)}
            valueLabelDisplay="auto"
            aria-labelledby="brain-min-strength"
            getAriaValueText={(v) => `Minimum connection strength ${v.toFixed(2)}`}
            sx={{ mx: 1 }}
          />
        </Box>
      </Box>

      <Box role="group" aria-label="Show" sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
        {NAMESPACES.map((ns) => {
          const on = filters.namespaces[ns.id] !== false;
          return (
            <Chip
              key={ns.id}
              clickable
              size="small"
              aria-pressed={on}
              onClick={() => toggleNs(ns.id)}
              label={`${ns.label} ${nsCounts[ns.id] || 0}`}
              icon={<Box aria-hidden="true" sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: namespaceColor(ns.id, palette), opacity: on ? 1 : 0.35, ml: '8px !important' }} />}
              variant={on ? 'filled' : 'outlined'}
              sx={{ opacity: on ? 1 : 0.7 }}
            />
          );
        })}
      </Box>
      {types.length > 0 && <TypeChips types={types} filters={filters} onToggle={toggleType} />}
    </Box>
  );
}

export default BrainControls;
