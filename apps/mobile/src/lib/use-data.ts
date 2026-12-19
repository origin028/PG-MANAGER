import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";

/** True when an API error means "nothing to show yet" (404/422) rather than a broken backend. */
export const isEmptyApiError = (status: number | null | undefined) => status === 404 || status === 422;

/** Every row of a paged list: servers send at most 100 at a time. */
export async function fetchAll<T>(path: string): Promise<T[]> {
  const get = (page: number) => api<{ items: T[]; total_pages?: number }>(`${path}${path.includes("?") ? "&" : "?"}page_size=100&page=${page}`);
  const first = await get(1);
  const rest = await Promise.all(Array.from({ length: Math.max(0, (first.total_pages ?? 1) - 1) }, (_, i) => get(i + 2)));
  return [first, ...rest].flatMap((p) => p.items ?? []);
}

/** Minimal fetch hook: loading / error / refresh, keeps the last good data while refreshing. */
export function useData<T>(path: string | null, load: (path: string) => Promise<T> = api) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [settledPath, setSettledPath] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [nonce, setNonce] = useState(0);
  const dataPath = useRef<string | null>(null);

  useEffect(() => {
    if (!path) return;
    let alive = true;
    load(path)
      .then((d) => { if (alive) { dataPath.current = path; setData(d); setError(null); setErrorStatus(null); } })
      .catch((e) => {
        if (!alive) return;
        if (dataPath.current !== path) setData(null); // never show another PG's (or month's) numbers under this one
        setErrorStatus(e instanceof ApiError ? e.status : null);
        setError(e instanceof Error ? e.message : "Something went wrong.");
      })
      .finally(() => { if (alive) { setSettledPath(path); setRefreshing(false); } });
    return () => { alive = false; };
  }, [path, nonce, load]);

  const reload = useCallback(() => { setRefreshing(true); setNonce((n) => n + 1); }, []);
  return { data, error, errorStatus, isEmptyError: isEmptyApiError(errorStatus), loading: !!path && settledPath !== path, refreshing, reload };
}
