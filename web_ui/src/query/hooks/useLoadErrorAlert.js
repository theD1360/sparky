import { useCallback, useEffect, useRef } from 'react';

/**
 * Reports a failed load with a blocking alert, but only when the user needs to know: the first load
 * failed (nothing to show yet; reported once until data arrives) or the failure answers a
 * user-initiated refresh. A background refetch (window focus, an event) that fails keeps the stale
 * data on screen and says nothing new.
 *
 * @param {object} query - A TanStack query result
 * @param {(error: Error) => string} describe - The message to show for an error
 * @returns {() => Promise<any>} `refresh()`: call it from a Refresh button instead of `query.refetch`
 */
export function useLoadErrorAlert(query, describe) {
  const { error, errorUpdatedAt, data, refetch } = query;
  const manualRef = useRef(false);
  const reportedFirstLoadRef = useRef(false);
  const describeRef = useRef(describe);
  describeRef.current = describe;

  useEffect(() => {
    if (data !== undefined) reportedFirstLoadRef.current = false;
  }, [data]);

  useEffect(() => {
    if (!error) return;
    const manual = manualRef.current;
    const firstLoad = data === undefined && !reportedFirstLoadRef.current;
    if (!manual && !firstLoad) return;
    manualRef.current = false;
    if (data === undefined) reportedFirstLoadRef.current = true;
    console.error('Load failed:', error);
    alert(describeRef.current(error));
    // errorUpdatedAt: one report per failure, not per render
  }, [error, errorUpdatedAt]); // eslint-disable-line react-hooks/exhaustive-deps -- data is read at failure time only

  return useCallback(async () => {
    manualRef.current = true;
    const result = await refetch();
    // A refresh that succeeded must not leave the flag set for a later background failure.
    manualRef.current = false;
    return result;
  }, [refetch]);
}
