import React, { useMemo, useState } from 'react';
import { Box, Typography } from '@mui/material';
import { useTeamAudit } from '../../query/hooks/useAudit';
import { ACTION_GROUPS, EventsTable, FilterBar, PagedList, dayBoundary } from '../admin/auditUi';

// Only what a team's events can be.
const TEAM_ACTIONS = ACTION_GROUPS.filter((g) => ['', 'team.', 'invite.'].includes(g.value)).map((g) =>
  g.value === 'team.' ? { value: 'team.', label: 'Team, members and sharing' } : g
);

const FIELDS = [
  { name: 'actor', label: 'Who (name or id)' },
  { name: 'action', label: 'Action', type: 'select', options: TEAM_ACTIONS, width: 220 },
  { name: 'from', label: 'From', type: 'date', width: 160 },
  { name: 'to', label: 'To', type: 'date', width: 160 },
];

/** A team's activity: who changed its members, invitations, documents, skills, MCP servers and knowledge (team.settings.manage). */
export default function TeamActivityTab({ teamId, teamName }) {
  const [filters, setFilters] = useState({});
  const params = useMemo(() => ({ ...filters, from: dayBoundary(filters.from, false), to: dayBoundary(filters.to, true) }), [filters]);
  const query = useTeamAudit(teamId, params);
  return (
    <Box sx={{ pt: 2 }}>
      <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 2 }}>
        What changed in {teamName}, newest first. Note and document text is never recorded, only titles.
      </Typography>
      <FilterBar fields={FIELDS} onChange={setFilters} />
      <PagedList query={query} loadingLabel="Loading team activity" errorFallback="Failed to load the team activity">
        <EventsTable events={query.items} label="Team activity" empty="No matching activity." />
      </PagedList>
    </Box>
  );
}
