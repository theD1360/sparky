import React, { useMemo } from 'react';
import { Box, ButtonBase, Typography } from '@mui/material';
import { groupForList, searchNodes, typeLabel } from '../../utils/brain';

/**
 * The same data as the map, as an accessible grouped list (namespace > type). It is what screen readers get
 * and what shows when WebGL is unavailable. Text only: nothing from the API is rendered as HTML.
 */
function BrainListView({ nodes, query, selectedId, onSelect }) {
  const shown = useMemo(() => {
    if (!query || !query.trim()) return nodes;
    return searchNodes(nodes, query);
  }, [nodes, query]);
  const groups = useMemo(() => groupForList(shown), [shown]);

  if (shown.length === 0) {
    return (
      <Box sx={{ p: 3 }}>
        <Typography sx={{ fontSize: 14, color: 'text.muted' }}>Nothing matches.</Typography>
      </Box>
    );
  }

  return (
    <Box component="div" aria-label="Things Sparky knows" sx={{ position: 'absolute', inset: 0, overflowY: 'auto', p: { xs: 1.5, sm: 2 } }}>
      {groups.map((g) => (
        <Box key={g.namespace} component="section" aria-label={`${g.label}, ${g.count} items`} sx={{ mb: 3 }}>
          <Typography component="h2" sx={{ fontSize: 15, fontWeight: 600, mb: 1 }}>
            {g.label} <Box component="span" sx={{ color: 'text.muted', fontWeight: 400 }}>({g.count})</Box>
          </Typography>
          {g.types.map((t) => (
            <Box key={t.type} sx={{ mb: 1.5 }}>
              <Typography component="h3" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', textTransform: 'none', mb: 0.5 }}>
                {typeLabel(t.type)}
              </Typography>
              <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none', display: 'flex', flexDirection: 'column' }}>
                {t.nodes.map((n) => (
                  <Box component="li" key={n.id}>
                    <ButtonBase
                      onClick={() => onSelect(n.id)}
                      aria-current={selectedId === n.id ? 'true' : undefined}
                      sx={{ width: '100%', minHeight: 44, justifyContent: 'flex-start', textAlign: 'left', flexDirection: 'column', alignItems: 'flex-start', px: 1.25, py: 0.75, borderRadius: '10px', bgcolor: selectedId === n.id ? 'surface.selected' : 'transparent', '&:hover': { bgcolor: 'surface.hover' } }}
                    >
                      <Typography sx={{ fontSize: 14 }}>
                        {n.label}
                        {!n.active && <Box component="span" sx={{ color: 'text.muted', fontSize: 12 }}> (pending)</Box>}
                      </Typography>
                      {n.summary && (
                        <Typography sx={{ fontSize: 12, color: 'text.muted', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                          {n.summary}
                        </Typography>
                      )}
                    </ButtonBase>
                  </Box>
                ))}
              </Box>
            </Box>
          ))}
        </Box>
      ))}
    </Box>
  );
}

export default BrainListView;
