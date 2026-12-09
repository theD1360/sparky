import React, { useState } from 'react';
import { Alert, Box, Button, ButtonBase, Chip, IconButton, Skeleton, Typography } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { Close as CloseIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { announce } from '../chat/announce';
import { useBrainNode, useForgetBrainNode } from '../../query/hooks/useBrain';
import {
  documentSourceLabel,
  entityNoteGroups,
  filterNeighboursByMinRelevance,
  forgetMessage,
  namespaceColor,
  namespaceLabel,
  relevanceLabel,
  safeHttpUrl,
  typeLabel,
} from '../../utils/brain';

// Links between Sparky's own views (the "About Sparky" group), in plain words.
const RELATION_LABELS = {
  SUPPORTS: 'Supports',
  IN_TENSION_WITH: 'In tension with',
  REFINES: 'Refines',
  EXAMPLE_OF: 'Example of',
};
export const relationLabel = (relation) => RELATION_LABELS[relation] || relation || 'Related';

const formatDate = (iso) => {
  const d = iso ? new Date(iso) : null;
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : null;
};

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const sizeLabel = (chars) => (typeof chars === 'number' ? `${chars.toLocaleString()} characters` : null);

/** What a document node shows: where it came from, how big it is, and a way to open it. */
function DocumentSection({ doc }) {
  const size = [
    typeof doc.passages === 'number' ? plural(doc.passages, 'passage', 'passages') : null,
    sizeLabel(doc.chars),
  ].filter(Boolean).join(' · ');
  const rows = [
    ['Size', size || null],
    ['Collection', doc.collection_name || null],
    ['Source', documentSourceLabel(doc)],
    ['Added', formatDate(doc.uploaded_at) || null],
  ].filter(([, value]) => value);
  return (
    <>
      <Box
        component="dl"
        aria-label="Document details"
        sx={{ m: 0, display: 'grid', gridTemplateColumns: 'auto 1fr', columnGap: 1.5, rowGap: 0.5, fontSize: 13 }}
      >
        {rows.map(([label, value]) => (
          <React.Fragment key={label}>
            <Box component="dt" sx={{ color: 'text.muted' }}>{label}</Box>
            <Box component="dd" sx={{ m: 0, overflowWrap: 'anywhere' }}>{value}</Box>
          </React.Fragment>
        ))}
      </Box>
      <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
        Sparky reads documents only through document search; they are not part of what it has learned.
      </Typography>
      <Box>
        <Button variant="contained" component={RouterLink} to={`/documents/${encodeURIComponent(doc.id)}`}>
          Open document
        </Button>
      </Box>
    </>
  );
}

/** Detail of the selected node: summary, evidence, sources, neighbours, and Forget when allowed. */
function BrainDetailPanel({ id, includeEpisodes = false, includeDocuments = false, minRelevance = 0, palette, sx, onClose, onSelectNeighbour, onForgotten }) {
  const { data, isPending, isError, error, refetch } = useBrainNode(id, includeEpisodes, includeDocuments);
  const forget = useForgetBrainNode();
  const [confirm, setConfirm] = useState(false);
  const [actionError, setActionError] = useState('');

  const node = data && data.node;
  const allNeighbors = (data && data.neighbors) || [];
  const doc = data && data.document && typeof data.document === 'object' ? data.document : null;
  const isEntity = Boolean(node && node.type === 'entity');
  // The list follows the "Minimum connection strength" slider, like the lines on the map.
  const neighbors = filterNeighboursByMinRelevance(allNeighbors, minRelevance);
  const noteGroups = isEntity ? entityNoteGroups(allNeighbors, minRelevance) : [];
  const noteIds = new Set(noteGroups.flatMap((g) => g.notes.map((nb) => nb.id)));
  const otherNeighbors = isEntity ? neighbors.filter((nb) => !noteIds.has(nb.id)) : neighbors;
  const hiddenCount = allNeighbors.length - neighbors.length;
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
          {node ? (doc && doc.filename) || node.label : notFound ? 'Not available' : 'Loading'}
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
              <Chip size="small" variant="outlined" label={isEntity ? `Entity: ${node.kind || 'other'}` : typeLabel(doc ? 'document' : node.type)} />
              {node.active === false && <Chip size="small" variant="outlined" label="Pending" />}
              {node.team_name ? <Chip size="small" variant="outlined" label={`${node.type === 'document' ? 'Team document' : 'Team note'}: ${node.team_name}`} /> : null}
            </Box>
            {doc && <DocumentSection doc={doc} />}
            {!doc && node.summary && <Typography sx={{ fontSize: 14, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{node.summary}</Typography>}
            {isEntity && (node.aliases || []).length > 0 && (
              <Typography sx={{ fontSize: 13, color: 'text.muted', overflowWrap: 'anywhere' }}>
                {`Also called ${node.aliases.join(', ')}`}
              </Typography>
            )}
            {!doc && (
            <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
              {`Seen ${node.evidence ?? 0} ${node.evidence === 1 ? 'time' : 'times'}`}
              {formatDate(node.updated_at) ? ` · Updated ${formatDate(node.updated_at)}` : ''}
              {formatDate(node.created_at) ? ` · Learned ${formatDate(node.created_at)}` : ''}
            </Typography>
            )}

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

            {isEntity && (
              <Box component="section" aria-label={`Everything known about ${node.label}`}>
                <Typography component="h3" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', mb: 0.5, overflowWrap: 'anywhere' }}>
                  {`Everything known about ${node.label}`}
                </Typography>
                {noteGroups.length === 0 && (
                  <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
                    {allNeighbors.length ? 'No notes at this connection strength.' : 'No notes linked yet.'}
                  </Typography>
                )}
                {noteGroups.map((g) => (
                  <Box key={g.type} sx={{ mb: 1 }}>
                    <Typography sx={{ fontSize: 11, fontWeight: 600, color: 'text.muted' }}>{`${g.label} · ${g.notes.length}`}</Typography>
                    <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
                      {g.notes.map((nb) => (
                        <Box component="li" key={nb.id}>
                          <ButtonBase
                            onClick={() => onSelectNeighbour(nb.id)}
                            sx={{ width: '100%', minHeight: 44, justifyContent: 'flex-start', textAlign: 'left', gap: 1, px: 1, borderRadius: '10px', '&:hover': { bgcolor: 'surface.hover' } }}
                          >
                            <Box aria-hidden="true" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: namespaceColor(nb.namespace, palette), flexShrink: 0 }} />
                            <Box sx={{ minWidth: 0 }}>
                              <Typography sx={{ fontSize: 13, overflowWrap: 'anywhere' }}>{nb.label}</Typography>
                              {typeof nb.relevance === 'number' && (
                                <Typography sx={{ fontSize: 11, color: 'text.muted' }} title={`Connection strength ${nb.relevance.toFixed(2)}`}>
                                  {relevanceLabel(nb.relevance)}
                                </Typography>
                              )}
                            </Box>
                          </ButtonBase>
                        </Box>
                      ))}
                    </Box>
                  </Box>
                ))}
              </Box>
            )}

            {otherNeighbors.length > 0 && (
              <Box component="section" aria-label="Connected to">
                <Typography component="h3" sx={{ fontSize: 12, fontWeight: 600, color: 'text.muted', mb: 0.5 }}>Connected to</Typography>
                <Box component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
                  {otherNeighbors.map((nb) => (
                    <Box component="li" key={nb.id}>
                      <ButtonBase
                        onClick={() => onSelectNeighbour(nb.id)}
                        sx={{ width: '100%', minHeight: 44, justifyContent: 'flex-start', textAlign: 'left', gap: 1, px: 1, borderRadius: '10px', '&:hover': { bgcolor: 'surface.hover' } }}
                      >
                        <Box aria-hidden="true" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: namespaceColor(nb.namespace, palette), flexShrink: 0 }} />
                        <Box sx={{ minWidth: 0 }}>
                          <Typography sx={{ fontSize: 13, overflowWrap: 'anywhere' }}>{nb.label}</Typography>
                          <Typography sx={{ fontSize: 11, color: 'text.muted' }}>
                            {nb.kind === 'similar' ? 'Similar' : relationLabel(nb.relation)}
                            {nb.relation === 'IN_TENSION_WITH' ? '' : nb.direction === 'out' ? ' (to it)' : nb.direction === 'in' ? ' (from it)' : ''}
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

            {hiddenCount > 0 && (
              <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
                {`${hiddenCount} weaker ${hiddenCount === 1 ? 'connection is' : 'connections are'} hidden by the strength slider.`}
              </Typography>
            )}

            {data.can_forget && !doc && (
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
        message={forgetMessage(node)}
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
