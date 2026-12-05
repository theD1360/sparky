import React, { useEffect, useRef } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { useAuth } from '../components/auth/AuthProvider';
import { queryClient as defaultClient } from './queryClient';
import { cancelBrainInvalidation } from './resourceEvents';

/**
 * Empties the cache when the signed-in account goes away or changes, so one account's chats, models
 * and admin data are never shown to the next. Signing in from nothing keeps the cache (it is empty).
 */
export function useClearCacheOnUserChange(client, userId) {
  const previous = useRef(userId);
  useEffect(() => {
    if (previous.current && previous.current !== userId) {
      cancelBrainInvalidation(client);
      client.clear();
    }
    previous.current = userId;
  }, [client, userId]);
}

function CacheScope({ client, children }) {
  const { user } = useAuth();
  useClearCacheOnUserChange(client, (user && user.id) || null);
  return children;
}

/** Provides the QueryClient. Must sit inside AuthProvider: the queries need the token. */
export function QueryProvider({ children, client = defaultClient }) {
  return (
    <QueryClientProvider client={client}>
      <CacheScope client={client}>{children}</CacheScope>
    </QueryClientProvider>
  );
}
