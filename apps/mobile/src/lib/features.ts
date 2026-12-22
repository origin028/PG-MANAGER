/**
 * What this server can do, as it reports in GET /health (`features`). The app hides screens the
 * backend has no data for (e.g. Attendance needs a fingerprint machine the Firestore backend never
 * has), instead of relying on a build flag. Fetched once per app start and shared.
 */
import { useEffect, useState } from "react";
import { api } from "./api";

export type Features = { attendance: boolean; expenses: boolean };
// Until the server answers (or if it can't be reached), show only what every backend supports.
const SAFE: Features = { attendance: false, expenses: true };

let cached: Features | null = null;
let pending: Promise<Features> | null = null;

function load(): Promise<Features> {
  pending ??= api<{ features?: Partial<Features> }>("/health", { auth: false })
    .then((d) => (cached = { ...SAFE, ...(d?.features ?? {}) }))
    .catch(() => {
      pending = null; // try again next time a screen asks
      return SAFE;
    });
  return pending;
}

/** `known` is false until the server has answered. */
export function useFeatures(): Features & { known: boolean } {
  const [f, setF] = useState<Features | null>(cached);
  useEffect(() => {
    let alive = true;
    if (!cached) load().then((v) => { if (alive) setF(v); });
    return () => { alive = false; };
  }, []);
  return { ...(f ?? SAFE), known: !!f };
}
