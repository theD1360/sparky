import { useQuery } from '@tanstack/react-query';
import { fetchModels } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

export const MODELS_STALE_TIME_MS = 5 * 60 * 1000;
const EMPTY = [];

/**
 * The models the server offers (can be 600+) and its default. Rarely changes, so it stays fresh for
 * five minutes. `models` is [] and `defaultModel` is '' until it loads.
 */
export function useModels() {
  const { token } = useAuth();
  const query = useQuery({
    queryKey: qk.models(),
    enabled: Boolean(token),
    staleTime: MODELS_STALE_TIME_MS,
    queryFn: fetchModels,
  });
  const data = query.data;
  return {
    ...query,
    models: (data && data.models) || EMPTY,
    defaultModel: (data && data.default) || '',
  };
}
