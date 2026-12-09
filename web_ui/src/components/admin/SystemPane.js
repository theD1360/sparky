import React, { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Collapse,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { Code as CodeIcon } from '@mui/icons-material';
import { useAdminMcpServers, useAdminSystem, useAdminToolCache } from '../../query/hooks/useAdmin';
import { usePermissions } from '../auth/usePermissions';
import { EmptyRow, LoadError, Loading, PaneHeader, Pill, SectionCard, StatCard, statGridSx, tableHeadSx } from './adminUi';

const mono = (t) => t.typography.fontFamilyMono;

/** Admin → System: server health and the tool chain cache (needs system.view). */
export default function SystemPane() {
  const { can } = usePermissions();
  const system = useAdminSystem();
  const cache = useAdminToolCache();
  // Which servers' tools have expired comes from the MCP list, which needs mcp.manage.
  const mcp = useAdminMcpServers({ enabled: can('mcp.manage') });
  const [showRaw, setShowRaw] = useState(false);
  const info = system.data || null;
  const cacheStatus = cache.data || null;
  const uptimeH = info ? Math.floor(info.uptime_seconds / 3600) : 0;
  const uptimeM = info ? Math.floor((info.uptime_seconds % 3600) / 60) : 0;
  const servers = mcp.data ? mcp.data.servers || [] : [];
  const cached = cacheStatus && cacheStatus.servers && typeof cacheStatus.servers === 'object' ? Object.entries(cacheStatus.servers) : [];

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      <PaneHeader title="System" description="Server health and the state of the tool chain cache." />

      <Box component="section" aria-label="System info">
        {system.isError && system.data === undefined ? (
          <LoadError error={system.error} fallback="Failed to load system info" onRetry={() => system.refetch()} />
        ) : system.isLoading ? (
          <Loading label="Loading system info" />
        ) : info ? (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <Box sx={statGridSx}>
              <StatCard
                label="Memory"
                value={`${info.memory_percent.toFixed(1)}%`}
                progress={info.memory_percent}
                detail={`${info.memory_used_mb.toFixed(0)} / ${info.memory_total_mb.toFixed(0)} MB`}
              />
              <StatCard
                label="Storage"
                value={`${info.disk_percent.toFixed(1)}%`}
                progress={info.disk_percent}
                detail={`${info.disk_used_gb.toFixed(1)} / ${info.disk_total_gb.toFixed(1)} GB`}
              />
              <StatCard label="Uptime" value={`${uptimeH}h`} detail={`${uptimeM} minutes`} />
              <StatCard label="Sessions" value={info.active_sessions} detail={`${info.total_connections} active connections`} />
            </Box>
            <SectionCard title="Runtime">
              {[
                ['Python version', info.python_version],
                ['Platform', info.platform],
                ['Server uptime', `${uptimeH} hours ${uptimeM} minutes`],
              ].map(([label, value]) => (
                <Box
                  key={label}
                  sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, px: 2.5, py: 1.5, borderTop: 1, borderColor: 'border.default' }}
                >
                  <Typography sx={{ fontSize: 14, color: 'text.muted' }}>{label}</Typography>
                  <Typography sx={{ fontSize: 13.5, fontFamily: mono, textAlign: 'right', overflowWrap: 'anywhere' }}>{value}</Typography>
                </Box>
              ))}
            </SectionCard>
          </Box>
        ) : (
          <Alert severity="info">No system information available.</Alert>
        )}
      </Box>

      {cache.isError && cache.data === undefined ? (
        <LoadError error={cache.error} fallback="Failed to load cache status" onRetry={() => cache.refetch()} />
      ) : cache.isLoading ? (
        <Loading label="Loading cache status" />
      ) : cacheStatus ? (
        <SectionCard
          title="Tool chain cache"
          description={`${cacheStatus.total_servers} ${cacheStatus.total_servers === 1 ? 'server' : 'servers'} cached${
            can('mcp.manage') ? ` · ${servers.filter((s) => s.expired).length} expired` : ''
          }`}
          actions={
            <>
              <Pill tone={cacheStatus.cache_initialized ? 'success' : 'neutral'}>
                {cacheStatus.cache_initialized ? 'Initialized' : 'Not initialized'}
              </Pill>
              <Button size="small" startIcon={<CodeIcon />} aria-expanded={showRaw} onClick={() => setShowRaw((v) => !v)}>
                {showRaw ? 'Hide raw JSON' : 'Show raw JSON'}
              </Button>
            </>
          }
        >
          <TableContainer sx={{ borderTop: 1, borderColor: 'border.default' }}>
            <Table size="small" aria-label="Cached toolchains" sx={tableHeadSx}>
              <TableHead>
                <TableRow>
                  <TableCell>Toolchain</TableCell>
                  <TableCell>Status</TableCell>
                  <TableCell align="right">Servers</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {cached.length === 0 ? (
                  <EmptyRow colSpan={3}>No toolchains cached yet.</EmptyRow>
                ) : (
                  cached.map(([id, entry]) => (
                    <TableRow key={id}>
                      <TableCell sx={{ fontFamily: mono, fontSize: 13 }}>{id}</TableCell>
                      <TableCell>
                        <Pill tone={entry && entry.active ? 'success' : 'neutral'}>{entry && entry.active ? 'Active' : 'Inactive'}</Pill>
                      </TableCell>
                      <TableCell align="right">{entry && entry.server_count !== undefined ? entry.server_count : ''}</TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </TableContainer>
          <Collapse in={showRaw} unmountOnExit>
            <Box
              component="pre"
              sx={{
                m: 0,
                p: 2,
                overflow: 'auto',
                fontSize: 13,
                fontFamily: mono,
                bgcolor: 'surface.code',
                color: 'text.secondary',
                borderTop: 1,
                borderColor: 'border.default',
              }}
            >
              {JSON.stringify(cacheStatus, null, 2)}
            </Box>
          </Collapse>
        </SectionCard>
      ) : (
        <Alert severity="info">Connect to chat to initialize the tool cache.</Alert>
      )}
    </Box>
  );
}
