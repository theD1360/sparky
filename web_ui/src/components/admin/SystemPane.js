import React from 'react';
import { Alert, Box, Typography } from '@mui/material';
import { useAdminMcpServers, useAdminSystem, useAdminToolCache } from '../../query/hooks/useAdmin';
import { usePermissions } from '../auth/usePermissions';
import { LoadError, Loading, PaneHeader, StatCard, statGridSx, surfaceSx } from './adminUi';

const mono = (t) => t.typography.fontFamilyMono;

/** Admin → System: server health and the tool chain cache (needs system.view). */
export default function SystemPane() {
  const { can } = usePermissions();
  const system = useAdminSystem();
  const cache = useAdminToolCache();
  // Which servers' tools have expired comes from the MCP list, which needs mcp.manage.
  const mcp = useAdminMcpServers({ enabled: can('mcp.manage') });
  const info = system.data || null;
  const cacheStatus = cache.data || null;
  const uptimeH = info ? Math.floor(info.uptime_seconds / 3600) : 0;
  const uptimeM = info ? Math.floor((info.uptime_seconds % 3600) / 60) : 0;
  const servers = mcp.data ? mcp.data.servers || [] : [];

  return (
    <Box>
      <PaneHeader title="System" description="Server health and the state of the tool chain cache." />

      <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600, mb: 1.5 }}>
        System info
      </Typography>
      {system.isError && system.data === undefined ? (
        <LoadError error={system.error} fallback="Failed to load system info" onRetry={() => system.refetch()} />
      ) : system.isLoading ? (
        <Loading label="Loading system info" />
      ) : info ? (
        <>
          <Box sx={statGridSx}>
            <StatCard
              label="Memory"
              value={`${info.memory_percent.toFixed(1)}%`}
              detail={`${info.memory_used_mb.toFixed(0)} / ${info.memory_total_mb.toFixed(0)} MB`}
            />
            <StatCard
              label="Storage"
              value={`${info.disk_percent.toFixed(1)}%`}
              detail={`${info.disk_used_gb.toFixed(1)} / ${info.disk_total_gb.toFixed(1)} GB`}
            />
            <StatCard label="Uptime" value={`${uptimeH}h`} detail={`${uptimeM} minutes`} />
            <StatCard
              label="Sessions"
              value={info.active_sessions}
              detail={`${info.total_connections} active connections`}
            />
          </Box>
          <Box sx={{ ...surfaceSx, mt: 2 }}>
            {[
              ['Python version', info.python_version],
              ['Platform', info.platform],
              ['Server uptime', `${uptimeH} hours ${uptimeM} minutes`],
            ].map(([label, value], index) => (
              <Box
                key={label}
                sx={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  gap: 2,
                  px: 2.5,
                  py: 1.5,
                  borderTop: index > 0 ? 1 : 0,
                  borderColor: 'border.default',
                }}
              >
                <Typography sx={{ fontSize: 14, color: 'text.muted' }}>{label}</Typography>
                <Typography sx={{ fontSize: 14, fontFamily: mono, textAlign: 'right', overflowWrap: 'anywhere' }}>
                  {value}
                </Typography>
              </Box>
            ))}
          </Box>
        </>
      ) : (
        <Alert severity="info">No system information available.</Alert>
      )}

      <Typography component="h3" sx={{ fontSize: 16, fontWeight: 600, mt: 4, mb: 1.5 }}>
        Tool chain cache
      </Typography>
      {cache.isError && cache.data === undefined ? (
        <LoadError error={cache.error} fallback="Failed to load cache status" onRetry={() => cache.refetch()} />
      ) : cache.isLoading ? (
        <Loading label="Loading cache status" />
      ) : cacheStatus ? (
        <>
          <Box sx={{ ...statGridSx, mb: 2 }}>
            <StatCard label="Cache initialized" value={cacheStatus.cache_initialized ? 'Yes' : 'No'} />
            <StatCard label="Total servers" value={cacheStatus.total_servers} />
            {can('mcp.manage') ? (
              <StatCard label="Expired servers" value={servers.filter((s) => s.expired).length} />
            ) : null}
          </Box>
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
              border: 1,
              borderColor: 'border.default',
              borderRadius: '14px',
            }}
          >
            {JSON.stringify(cacheStatus, null, 2)}
          </Box>
        </>
      ) : (
        <Alert severity="info">Connect to chat to initialize the tool cache.</Alert>
      )}
    </Box>
  );
}
