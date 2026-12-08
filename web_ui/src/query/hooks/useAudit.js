import { useInfiniteQuery } from '@tanstack/react-query';
import { fetchAdminAudit, fetchAdminMcpAudit, fetchTeamAudit } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const NONE = [];

/** Keyset-paged list: `items` is every page loaded so far, `fetchNextPage` loads the next one. */
function useCursorList(queryKey, fetchPage, field, enabled) {
  const query = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: undefined,
    getNextPageParam: (last) => (last && last.next_cursor) || undefined,
    enabled,
  });
  const items = query.data ? query.data.pages.flatMap((p) => (p && p[field]) || NONE) : NONE;
  return { ...query, items };
}

/** Admin & team activity (audit.view). `filters`: { actor, action, target_type, team_id, from, to }. */
export function useAdminAudit(filters, { enabled = true } = {}) {
  const { token } = useAuth();
  return useCursorList(
    qk.admin.audit('events', filters),
    (before) => fetchAdminAudit({ ...filters, before }),
    'events',
    Boolean(enabled && token)
  );
}

/** Calls MCP clients made (audit.view). `filters`: { user, tool, ok, from, to }. */
export function useAdminMcpAudit(filters, { enabled = true } = {}) {
  const { token } = useAuth();
  return useCursorList(
    qk.admin.audit('mcp', filters),
    (before) => fetchAdminMcpAudit({ ...filters, before }),
    'calls',
    Boolean(enabled && token)
  );
}

/** One team's activity (team.settings.manage in that team). `filters`: { actor, action, from, to }. */
export function useTeamAudit(teamId, filters, { enabled = true } = {}) {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return useCursorList(
    qk.teamAudit(userId, teamId, filters),
    (before) => fetchTeamAudit(teamId, { ...filters, before }),
    'events',
    Boolean(enabled && teamId && userId && token)
  );
}
