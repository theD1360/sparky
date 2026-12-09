import React, { useMemo, useState } from 'react';
import { Box, Button, Tab, Tabs } from '@mui/material';
import { Download as DownloadIcon } from '@mui/icons-material';
import { announce } from '../chat/announce';
import { useAdminAudit, useAdminMcpAudit } from '../../query/hooks/useAudit';
import { exportAdminAudit } from '../../services/api';
import { saveBlob } from '../../utils/documents';
import { ActionMessage, PaneHeader, errorText } from './adminUi';
import { ACTION_GROUPS, EventsTable, FilterBar, McpCallsTable, PagedList, dayBoundary } from './auditUi';

const EVENT_FIELDS = [
  { name: 'actor', label: 'Who (name or id)' },
  { name: 'action', label: 'Action', type: 'select', options: ACTION_GROUPS, width: 200 },
  { name: 'from', label: 'From', type: 'date', width: 160 },
  { name: 'to', label: 'To', type: 'date', width: 160 },
];

const MCP_FIELDS = [
  { name: 'user', label: 'User (name or id)' },
  { name: 'tool', label: 'Tool' },
  {
    name: 'ok',
    label: 'Result',
    type: 'select',
    options: [
      { value: '', label: 'Any' },
      { value: 'true', label: 'OK' },
      { value: 'false', label: 'Failed' },
    ],
    width: 130,
  },
  { name: 'from', label: 'From', type: 'date', width: 160 },
  { name: 'to', label: 'To', type: 'date', width: 160 },
];

/** The filters as server params: the day inputs become instants. */
const toParams = (f) => ({ ...f, from: dayBoundary(f.from, false), to: dayBoundary(f.to, true) });

function EventsTab() {
  const [filters, setFilters] = useState({});
  const params = useMemo(() => toParams(filters), [filters]);
  const query = useAdminAudit(params);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);

  const exportCsv = async () => {
    setBusy(true);
    setMessage(null);
    try {
      saveBlob(await exportAdminAudit(params), 'sparky-audit-log.csv');
      announce('Audit log exported');
    } catch (e) {
      setMessage({ ok: false, text: errorText(e, 'Failed to export the audit log') });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box>
      <FilterBar
        fields={EVENT_FIELDS}
        onChange={setFilters}
        actions={
          <Button variant="outlined" startIcon={<DownloadIcon />} onClick={exportCsv} disabled={busy}>
            Export CSV
          </Button>
        }
      />
      <ActionMessage message={message} onClose={() => setMessage(null)} />
      <PagedList query={query} loadingLabel="Loading the audit log" errorFallback="Failed to load the audit log">
        <EventsTable events={query.items} />
      </PagedList>
    </Box>
  );
}

function McpTab() {
  const [filters, setFilters] = useState({});
  const params = useMemo(() => toParams(filters), [filters]);
  const query = useAdminMcpAudit(params);
  return (
    <Box>
      <FilterBar fields={MCP_FIELDS} onChange={setFilters} />
      <PagedList query={query} loadingLabel="Loading MCP calls" errorFallback="Failed to load the MCP calls">
        <McpCallsTable calls={query.items} />
      </PagedList>
    </Box>
  );
}

/** Admin → Audit log: what admins and teams changed, and what MCP apps did (needs audit.view). */
export default function AuditPane() {
  const [tab, setTab] = useState('events');
  return (
    <Box>
      <PaneHeader
        title="Audit log"
        description="Who changed what, newest first. Secrets, passwords, invitation links and note or document text are never recorded."
      />
      <Tabs value={tab} onChange={(_, v) => setTab(v)} aria-label="Audit log sections" sx={{ mb: 2, minHeight: 40, borderBottom: 1, borderColor: 'border.default', '& .MuiTab-root': { minHeight: 40, textTransform: 'none', fontSize: 14 } }}>
        <Tab value="events" label="Admin & team activity" id="audit-tab-events" aria-controls="audit-panel" />
        <Tab value="mcp" label="MCP app calls" id="audit-tab-mcp" aria-controls="audit-panel" />
      </Tabs>
      <Box role="tabpanel" id="audit-panel" aria-labelledby={`audit-tab-${tab}`}>
        {tab === 'events' ? <EventsTab /> : <McpTab />}
      </Box>
    </Box>
  );
}
