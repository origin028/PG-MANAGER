import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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

/** One page of a cursor-paged list, as the server sends it. */
export type Page<T> = { items: T[]; total: number; next_cursor?: string | null };

/**
 * A cursor-paged list: the first page loads like useData, loadMore() appends the next one.
 * `path` already asks for paging (page_size, and paged=true where the server needs it).
 */
export function usePaged<T>(path: string | null) {
  const first = useData<Page<T> | T[]>(path);
  const page = first.data && !Array.isArray(first.data) ? first.data : null;
  // What loadMore() added, valid only for the first page it was loaded after (a reload starts again).
  const [extra, setExtra] = useState<{ base: unknown; items: T[]; cursor: string | null; error: string | null }>({ base: null, items: [], cursor: null, error: null });
  const [loadingMore, setLoadingMore] = useState(false);
  const now = useMemo(() => (extra.base === first.data ? extra : { base: first.data, items: [] as T[], cursor: page?.next_cursor ?? null, error: null }),
    [extra, first.data, page]);

  const loadMore = useCallback(async () => {
    if (!path || !now.cursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const next = await api<Page<T>>(`${path}${path.includes("?") ? "&" : "?"}after=${encodeURIComponent(now.cursor)}`);
      setExtra({ base: now.base, items: [...now.items, ...(next.items ?? [])], cursor: next.next_cursor ?? null, error: null });
    } catch (e) {
      setExtra({ ...now, error: e instanceof Error ? e.message : "Something went wrong." });
    } finally { setLoadingMore(false); }
  }, [path, now, loadingMore]);

  const items = [...(Array.isArray(first.data) ? first.data : page?.items ?? []), ...now.items];
  return { ...first, items, total: page?.total ?? items.length, hasMore: !!now.cursor, loadMore, loadingMore, moreError: now.error };
}
