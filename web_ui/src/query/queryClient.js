import { QueryClient } from '@tanstack/react-query';

/** Statuses that will not change by asking again: do not retry them. */
const NO_RETRY_STATUSES = [401, 403, 404];
const MAX_QUERY_RETRIES = 1;

/** Retry rule for queries: once, and never for an auth or not-found answer. */
export function shouldRetryQuery(failureCount, error) {
  if (error && NO_RETRY_STATUSES.includes(error.status)) return false;
  return failureCount < MAX_QUERY_RETRIES;
}

/**
 * One client for the app. Lists stay fresh for 30 seconds (longer-lived data, such as the models
 * list, sets its own staleTime); the resource_event invalidations in resourceEvents.js do the rest.
 */
export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30 * 1000,
        retry: shouldRetryQuery,
        refetchOnWindowFocus: true,
      },
      mutations: {
        retry: 0,
      },
    },
  });
}

export const queryClient = createQueryClient();
