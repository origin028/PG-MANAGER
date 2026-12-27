/**
 * API client for the PG backend. Mirrors packages/api-client semantics:
 * bearer auth, single-flight refresh with rotation, `{success,data}` unwrapping, stable error codes.
 * Tokens live in the OS keychain/keystore (expo-secure-store); on web, in sessionStorage.
 */
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";
import { DEMO, demoApi, recordResponse } from "@/demo"; // DEMO-MODE

export const API_URL = (process.env.EXPO_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/api\/v1\/?$/i, "").replace(/\/$/, "");
/** Public address of this web app (used in join links / QR posters). On the web it is simply where we are. */
/** Android app download (the latest EAS build). Set EXPO_PUBLIC_ANDROID_APK_URL, or update this link after each new build. */
export const ANDROID_APK_URL = (process.env.EXPO_PUBLIC_ANDROID_APK_URL || "https://expo.dev/artifacts/eas/zKcZurb_g6YBX7dmCxu3PzgPdLYyl3DS7j0EfVwL9BI.apk").trim();
export const APP_URL = (process.env.EXPO_PUBLIC_APP_URL ?? (typeof window !== "undefined" && window.location?.origin ? window.location.origin : "http://localhost:8081")).replace(/\/$/, "");

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown) {
    super(message);
  }
}

type Tokens = { access: string; refresh: string; clientType: string };
const KEY = "origin.tokens";

const store = {
  async get(): Promise<Tokens | null> {
    const raw = Platform.OS === "web" ? globalThis.sessionStorage?.getItem(KEY) : await SecureStore.getItemAsync(KEY);
    return raw ? (JSON.parse(raw) as Tokens) : null;
  },
  async set(t: Tokens) {
    const raw = JSON.stringify(t);
    if (Platform.OS === "web") globalThis.sessionStorage?.setItem(KEY, raw);
    else await SecureStore.setItemAsync(KEY, raw);
  },
  async clear() {
    if (Platform.OS === "web") globalThis.sessionStorage?.removeItem(KEY);
    else await SecureStore.deleteItemAsync(KEY);
  },
};
export const tokenStore = store;

let onExpired: (() => void) | null = null;
export const setSessionExpiredHandler = (fn: () => void) => { onExpired = fn; };

let refreshing: Promise<boolean> | null = null;
async function refresh(): Promise<boolean> {
  const t = await store.get();
  if (!t) return false;
  const res = await fetch(`${API_URL}/api/v1/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: t.refresh, client_type: t.clientType }),
  }).catch(() => null);
  // No signal or a struggling server is not an expired session: keep the tokens (and the user's data).
  if (!res) throw new ApiError(0, "NETWORK", "Can't reach the server. Check your internet connection.");
  // Only the server saying "no" (401/403) ends the session; anything else (busy, a proxy error page,
  // an odd 4xx while it's waking up) keeps the tokens and lets the user tap Retry.
  const rejected = res.status === 401 || res.status === 403;
  if (!res.ok && !rejected) throw new ApiError(res.status, "SERVER_BUSY", "The server is busy. Please try again in a moment.");
  const d = res.ok ? ((await res.json().catch(() => null))?.data ?? null) : null;
  if (res.ok && !d) throw new ApiError(res.status, "SERVER_BUSY", "The server is busy. Please try again in a moment.");
  // Signed out (or signed in as someone else) while this was in flight: leave that session alone.
  if ((await store.get())?.refresh !== t.refresh) return false;
  if (!d) {
    await store.clear();
    onExpired?.();
    return false;
  }
  await store.set({ access: d.access_token, refresh: d.refresh_token, clientType: t.clientType });
  return true;
}

/** Seconds until this JWT expires (Infinity if it can't be read). */
function secondsLeft(jwt: string): number {
  try {
    const part = jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const { exp } = JSON.parse(atob(part.padEnd(part.length + ((4 - (part.length % 4)) % 4), "=")));
    return typeof exp === "number" ? exp - Date.now() / 1000 : Infinity;
  } catch {
    return Infinity;
  }
}

/** Swap an about-to-expire access token for a fresh one before using it, so requests never go
 * out with a stale token (each of those is a 401 the browser logs in red, even though we recover). */
export async function freshAccess(): Promise<string | null> {
  const t = await store.get();
  if (!t) return null;
  if (secondsLeft(t.access) > 45) return t.access;
  refreshing ??= refresh().finally(() => (refreshing = null));
  if (!(await refreshing)) return null;
  return (await store.get())?.access ?? null;
}

/** Changing a password ends every older session. Servers that reply with new tokens expect this device to use them. */
export async function keepSession(d: { access_token?: string; refresh_token?: string } | null | undefined) {
  const t = await store.get();
  if (t && d?.access_token && d.refresh_token) await store.set({ ...t, access: d.access_token, refresh: d.refresh_token });
}

/** Set by the app shell: called when the server says this resident's app access is off. */
export const onPortalOff: { current: null | (() => void) } = { current: null };

function messageFrom(body: any, status: number): ApiError {
  const e = body?.error;
  const detail = Array.isArray(e?.details) && e.details.length ? String(e.details[0]).split(": ").pop() : undefined;
  return new ApiError(status, e?.code ?? "HTTP_ERROR", detail || e?.message || "Something went wrong. Please try again.", e?.details);
}

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown; auth?: boolean } = {}): Promise<T> {
  const { json, auth = true, ...rest } = init;
  if (DEMO) return demoApi(path, (rest.method ?? "GET").toUpperCase(), json, (await store.get())?.access) as Promise<T>; // DEMO-MODE
  const send = async () => {
    const headers = new Headers(rest.headers);
    if (json !== undefined) headers.set("Content-Type", "application/json");
    if (auth) {
      const access = await freshAccess();
      if (access) headers.set("Authorization", `Bearer ${access}`);
    }
    return fetch(`${API_URL}/api/v1${path}`, { ...rest, headers, body: json !== undefined ? JSON.stringify(json) : rest.body });
  };
  let res: Response;
  try {
    res = await send();
    if (res.status === 401 && auth && !path.startsWith("/auth/")) {
      refreshing ??= refresh().finally(() => (refreshing = null));
      if (await refreshing) res = await send();
    }
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, "NETWORK", "Can't reach the server. Check your internet connection.");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok || body?.success === false) {
    if (body?.error?.code === "PORTAL_OFF") onPortalOff.current?.();
    throw messageFrom(body, res.status);
  }
  recordResponse(path, (rest.method ?? "GET").toUpperCase(), body && "data" in body ? body.data : body); // DEMO-MODE
  return (body && "data" in body ? body.data : body) as T;
}
