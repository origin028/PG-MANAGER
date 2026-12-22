import { useEffect, useState, useSyncExternalStore } from "react";
import { API_URL, api, freshAccess } from "./api";
import { DEMO, DEMO_IMAGE } from "@/demo"; // DEMO-MODE

export type Property = { id: string; name: string; property_type?: string; city?: string };

/** The PG picked on one screen stays picked on every owner screen (Home, Residents, Rooms, Money...). */
const KEY = "origin.selectedPg";
const saved = () => { try { return globalThis.sessionStorage?.getItem(KEY) ?? null; } catch { return null; } };
let selected: string | null = saved(); // web: survives a page refresh in the same tab
const listeners = new Set<() => void>();
const selection = {
  get: () => selected,
  set: (id: string | null) => {
    selected = id;
    try { if (id) globalThis.sessionStorage?.setItem(KEY, id); else globalThis.sessionStorage?.removeItem(KEY); } catch { /* storage may be blocked */ }
    listeners.forEach((l) => l());
  },
  subscribe: (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
};

let propsCache: Property[] = [];
let propsLoading = true;
let propsError: string | null = null;
const propsListeners = new Set<() => void>();
const notifyProps = () => propsListeners.forEach((l) => l());

let epoch = 0; // bumped on sign-out, so a slow reply can't put the last owner's PGs back

/** Forget the signed-in owner's PGs (sign-out, session expiry). */
export function resetOwnerState() {
  epoch++;
  propsCache = [];
  propsLoading = true;
  propsError = null;
  selection.set(null);
  notifyProps();
}

export async function reloadProperties() {
  const started = epoch;
  try {
    const d = await api<Property[] | { items: Property[] }>("/properties");
    if (started !== epoch) return;
    const list = Array.isArray(d) ? d : (d?.items ?? []);
    propsCache = list;
    propsError = null;
    if (!selection.get() || !list.some((p) => p.id === selection.get())) selection.set(list[0]?.id ?? null);
  } catch (e) {
    // Keep the PGs we know about: a failed request doesn't mean the owner has none.
    if (started === epoch) propsError = (e as Error).message;
  } finally {
    if (started === epoch) {
      propsLoading = false;
      notifyProps();
    }
  }
}

/** Why the PG list could not be loaded, if it could not. */
export const propertiesError = () => propsError;

/** The owner's PGs; most screens work on one at a time and share the choice. */
export function useProperties() {
  const [, setTick] = useState(0);
  const current = useSyncExternalStore(selection.subscribe, selection.get, selection.get);
  useEffect(() => {
    const listener = () => setTick((t) => t + 1);
    propsListeners.add(listener);
    reloadProperties();
    return () => { propsListeners.delete(listener); };
  }, []);
  return { props: propsCache, loading: propsLoading, current, setCurrent: selection.set, reload: reloadProperties };
}

/** Loads a protected KYC image with the bearer token and returns a data URI (works on iOS, Android, web). */
export async function loadProtectedImage(path: string): Promise<string> {
  if (DEMO) return DEMO_IMAGE; // DEMO-MODE
  const access = await freshAccess();
  const res = await fetch(`${API_URL}/api/v1${path}`, { headers: access ? { Authorization: `Bearer ${access}` } : {} });
  if (!res.ok) throw new Error("Document not available");
  const blob = await res.blob();
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(new Error("Could not read document"));
    r.readAsDataURL(blob);
  });
}

export const listOf = <T,>(d: T[] | { items: T[] } | null | undefined): T[] => (!d ? [] : Array.isArray(d) ? d : d.items ?? []);

/** Resolves a protected image path (e.g. a resident's own avatar) to a displayable data URI. Not owner-specific — any authenticated role can use this, since it's a plain bearer-token fetch. */
export function useProtectedImage(path: string | null | undefined): string | null {
  const [uri, setUri] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    let live = true;
    loadProtectedImage(path).then((u) => { if (live) setUri(u); }).catch(() => { if (live) setUri(null); });
    return () => { live = false; };
  }, [path]);
  return uri;
}

/** What comes back of a deposit at move-out under the server's DEPOSIT_REFUND_PERCENT (sent as deposit_refund_percent
 * by /settings/company), rounded down to the paisa the way the server does. Null until the percent is known. */
export function depositRefund(deposit: number, percent: number | null | undefined): number | null {
  if (percent == null || !Number.isFinite(deposit)) return null;
  return Math.floor(Math.round(deposit * 100) * percent / 100) / 100;
}
