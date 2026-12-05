import { useQuery } from '@tanstack/react-query';
import { fetchMe } from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

/**
 * The signed-in account as the server has it now (roles, verified flag, last login).
 * AuthProvider keeps the identity used to sign requests; this is the cached, refreshable copy
 * the account screens read.
 */
export function useMe() {
  const { token } = useAuth();
  return useQuery({
    queryKey: qk.me(),
    enabled: Boolean(token),
    queryFn: fetchMe,
  });
}
