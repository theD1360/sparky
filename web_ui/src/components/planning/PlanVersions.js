import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Alert, Box, Skeleton, Typography } from '@mui/material';
import { planStatusLabel } from './PlanParts';
import { usePlanVersions } from '../../query/hooks/usePlans';
import { formatUploaded } from '../../utils/documents';

/**
 * The versions of a plan, newest first: version number, date, who wrote it (you or Sparky) and its status. The version
 * being looked at is marked; any other opens read-only in the viewer. A proposed change that nobody approved yet is
 * listed too.
 */
function PlanVersions({ planId, currentId }) {
  const { data, isPending, isError } = usePlanVersions(planId);
  if (isPending) return <Skeleton variant="rounded" height={48} aria-label="Loading the versions" role="status" />;
  if (isError) return <Alert severity="warning">Could not load the versions.</Alert>;
  const versions = Array.isArray(data) ? data : [];
  return (
    <Box component="ul" aria-label="Versions" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {versions.map((v) => {
        const label = v.proposal ? 'Proposed change' : `Version ${v.version}`;
        const here = v.id === currentId;
        return (
          <Box component="li" key={v.id} sx={{ fontSize: 13.5, display: 'flex', gap: 0.75, flexWrap: 'wrap', alignItems: 'baseline' }}>
            {here ? (
              <Typography component="span" sx={{ fontSize: 'inherit', fontWeight: 600 }}>{`${label} (this one)`}</Typography>
            ) : (
              <RouterLink to={`/documents/${encodeURIComponent(v.id)}`}>{label}</RouterLink>
            )}
            <Typography component="span" sx={{ fontSize: 'inherit', color: 'text.muted' }}>
              {`· ${formatUploaded(v.created_at)} · ${v.author === 'user' ? 'you' : 'Sparky'} · ${planStatusLabel(v.status)} · ${v.step_count} ${v.step_count === 1 ? 'step' : 'steps'}${v.is_latest ? ' · current' : ''}`}
              {v.note ? ` · ${v.note}` : ''}
            </Typography>
          </Box>
        );
      })}
    </Box>
  );
}

export default PlanVersions;
