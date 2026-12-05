import React from 'react';
import { Box, Button, Chip, FormControlLabel, InputAdornment, Slider, Switch, TextField, Typography } from '@mui/material';
import { Search as SearchIcon } from '@mui/icons-material';
import { NAMESPACES, namespaceColor, typeLabel } from '../../utils/brain';

/** Search, namespace toggles, type chips, similarity switch, reset and list-view toggle. */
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
  minRelevance,
  onMinRelevanceChange,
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

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, p: { xs: 1.5, sm: 2 }, borderBottom: 1, borderColor: 'border.default' }}>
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
          sx={{ flex: '1 1 220px', maxWidth: 420 }}
        />
        <Typography role="status" sx={{ fontSize: 12, color: 'text.muted', minWidth: 70 }}>
          {searching ? `${matchCount} ${matchCount === 1 ? 'match' : 'matches'}` : ''}
        </Typography>
        <Box sx={{ flex: 1 }} />
        <FormControlLabel
          sx={{ m: 0 }}
          control={
            <Switch
              checked={filters.showSimilar}
              onChange={(e) => onFiltersChange({ ...filters, showSimilar: e.target.checked })}
              slotProps={{ input: { 'aria-label': 'Show similarity links' } }}
            />
          }
          label={<Typography sx={{ fontSize: 13 }}>Similar links</Typography>}
        />
        <FormControlLabel
          sx={{ m: 0 }}
          control={
            <Switch
              checked={showEpisodes}
              onChange={(e) => onShowEpisodesChange(e.target.checked)}
              slotProps={{ input: { 'aria-label': 'Show episodes' } }}
            />
          }
          label={<Typography sx={{ fontSize: 13 }}>Show episodes</Typography>}
        />
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, width: 320 }}>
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
          />
        </Box>
        {!listView && (
          <Button variant="outlined" size="small" onClick={onResetView}>
            Reset view
          </Button>
        )}
        <Button variant="outlined" size="small" aria-pressed={listView} disabled={!canUseGraph} onClick={onToggleList}>
          List view
        </Button>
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
      {types.length > 0 && (
        <Box role="group" aria-label="Types" sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
          {types.map(({ type, count }) => {
            const on = !filters.hiddenTypes.includes(type);
            return (
              <Chip
                key={type}
                clickable
                size="small"
                aria-pressed={on}
                onClick={() => toggleType(type)}
                label={`${typeLabel(type)} ${count}`}
                variant={on ? 'filled' : 'outlined'}
                sx={{ opacity: on ? 1 : 0.7 }}
              />
            );
          })}
        </Box>
      )}
    </Box>
  );
}

export default BrainControls;
