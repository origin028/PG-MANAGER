import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "./api";

/** True when an API error means "nothing to show yet" (404/422) rather than a broken backend. */
export const isEmptyApiError = (status: number | null | undefined) => status === 404 || status === 422;

/** Minimal fetch hook: loading / error / refresh, keeps the last good data while refreshing. */
export function useData<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [settledPath, setSettledPath] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!path) return;
    let alive = true;
    api<T>(path)
      .then((d) => { if (alive) { setData(d); setError(null); setErrorStatus(null); } })
      .catch((e) => {
        if (!alive) return;
        setErrorStatus(e instanceof ApiError ? e.status : null);
        setError(e instanceof Error ? e.message : "Something went wrong.");
      })
      .finally(() => { if (alive) { setSettledPath(path); setRefreshing(false); } });
    return () => { alive = false; };
  }, [path, nonce]);

  const reload = useCallback(() => { setRefreshing(true); setNonce((n) => n + 1); }, []);
  return { data, error, errorStatus, isEmptyError: isEmptyApiError(errorStatus), loading: !!path && settledPath !== path, refreshing, reload };
}
