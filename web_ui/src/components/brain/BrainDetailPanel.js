import React, { useState } from 'react';
import { Alert, Box, Button, ButtonBase, Chip, IconButton, Skeleton, Typography } from '@mui/material';
import { Close as CloseIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useBrainNode, useForgetBrainNode } from '../../query/hooks/useBrain';
import { namespaceColor, namespaceLabel, relevanceLabel, safeHttpUrl, typeLabel } from '../../utils/brain';

const formatDate = (iso) => {
  const d = iso ? new Date(iso) : null;
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : null;
};

/** Detail of the selected node: summary, evidence, sources, neighbours, and Forget when allowed. */
function BrainDetailPanel({ id, includeEpisodes = false, palette, sx, onClose, onSelectNeighbour, onForgotten }) {
  const { data, isPending, isError, error, refetch } = useBrainNode(id, includeEpisodes);
  const forget = useForgetBrainNode();
  const [confirm, setConfirm] = useState(false);
  const [actionError, setActionError] = useState('');

  const node = data && data.node;
  const neighbors = (data && data.neighbors) || [];
  const notFound = isError && error && error.status === 404;

  const doForget = async () => {
    try {
      await forget.mutateAsync(id);
      announce('Forgotten');
      setConfirm(false);
      if (onForgotten) onForgotten(id);
    } catch (e) {
      setConfirm(false);
      setActionError((e && (e.detail || e.message)) || 'Could not forget this.');
    }
  };

  return (
    <Box
      component="aside"
      aria-label="Details"
      sx={{ bgcolor: 'surface.raised', border: 1, borderColor: 'border.default', display: 'flex', flexDirection: 'column', overflow: 'hidden', ...sx }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, p: 2, pb: 1 }}>
        <Typography component="h2" sx={{ flex: 1, fontSize: 16, fontWeight: 600, overflowWrap: 'anywhere' }}>
          {node ? node.label : notFound ? 'Not available' : 'Loading'}
        </Typography>
        <IconButton size="small" aria-label="Close details" onClick={onClose}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto', px: 2, pb: 2, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        {isPending && (
          <Box aria-label="Loading details" role="status">
            <Skeleton variant="text" width="60%" />
            <Skeleton variant="text" />
            <Skeleton variant="text" />
          </Box>
        )}
        {notFound && <Typography sx={{ fontSize: 14, color: 'text.muted' }}>This is no longer in Sparky&apos;s memory.</Typography>}
        {isError && !notFound && (
          <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>}>
            {(error && (error.detail || error.message)) || 'Could not load details.'}
          </Alert>
        )}
        {actionError && <Alert severity="error" onClose={() => setActionError('')}>{actionError}</Alert>}
        {node && (
          <>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
              <Chip
                size="small"
                label={namespaceLabel(node.namespace)}
                icon={<Box aria-hidden="true" sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: namespaceColor(node.namespace, palette), ml: '8px !important' }} />}
              />
              <Chip size="small" variant="outlined" label={typeLabel(node.type)} />
              {node.active === false && <Chip size="small" variant="outlined" label="Pending" />}
            </Box>
            <Typography sx={{ fontSize: 14, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{node.summary}</Typography>
            <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
              {`Seen ${node.evidence ?? 0} ${node.evidence === 1 ? 'time' : 'times'}`}
              {formatDate(node.updated_at) ? ` · Updated ${formatDate(node.updated_at)}` : ''}
              {formatDate(node.created_at) ? ` · Learned ${formatDate(node.created_at)}` : ''}
            </Typography>

            {(node.sources || []).length > 0 && (
              <Box component="section" aria-label="Sources">
                <Typography component="h3" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', mb: 0.5 }}>Sources</Typography>
                <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
                  {node.sources.map((s, i) => {
                    const href = safeHttpUrl(s && s.url);
                    const title = (s && typeof s.title === 'string' && s.title) || (s && s.url) || 'Source';
                    return (
                      <Box component="li" key={`${i}-${s && s.url}`} sx={{ fontSize: 13, py: 0.25, overflowWrap: 'anywhere' }}>
                        {href ? (
                          <Box component="a" href={href} target="_blank" rel="noopener noreferrer" sx={{ color: 'text.primary' }}>
                            {title}
                          </Box>
                        ) : (
                          <span>{title}</span>
                        )}
                      </Box>
                    );
                  })}
                </Box>
              </Box>
            )}

            {neighbors.length > 0 && (
              <Box component="section" aria-label="Connected to">
                <Typography component="h3" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', mb: 0.5 }}>Connected to</Typography>
                <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
                  {neighbors.map((nb) => (
                    <Box component="li" key={nb.id}>
                      <ButtonBase
                        onClick={() => onSelectNeighbour(nb.id)}
                        sx={{ width: '100%', minHeight: 44, justifyContent: 'flex-start', textAlign: 'left', gap: 1, px: 1, borderRadius: '10px', '&:hover': { bgcolor: 'surface.hover' } }}
                      >
                        <Box aria-hidden="true" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: namespaceColor(nb.namespace, palette), flexShrink: 0 }} />
                        <Box sx={{ minWidth: 0 }}>
                          <Typography sx={{ fontSize: 13, overflowWrap: 'anywhere' }}>{nb.label}</Typography>
                          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>
                            {nb.kind === 'similar' ? 'Similar' : nb.relation || 'Related'}
                            {nb.direction === 'out' ? ' (to it)' : nb.direction === 'in' ? ' (from it)' : ''}
                            {typeof nb.relevance === 'number' && (
                              <Box component="span" title={`Connection strength ${nb.relevance.toFixed(2)}`}>
                                {` · ${relevanceLabel(nb.relevance)}`}
                              </Box>
                            )}
                          </Typography>
                        </Box>
                      </ButtonBase>
                    </Box>
                  ))}
                </Box>
              </Box>
            )}

            {data.can_forget && (
              <Box>
                <Button variant="outlined" color="error" onClick={() => setConfirm(true)}>
                  Forget
                </Button>
              </Box>
            )}
          </>
        )}
      </Box>
      <ConfirmDialog
        open={confirm}
        title="Forget this?"
        message={node ? `Sparky will forget "${node.label}". This can't be undone.` : ''}
        confirmLabel="Forget"
        destructive
        busy={forget.isPending}
        onConfirm={doForget}
        onClose={() => setConfirm(false)}
      />
    </Box>
  );
}

export default BrainDetailPanel;
