/**
 * The one-time token from a "create your password" email: https://<site>/create-password#token=...
 * Picked up as soon as the app's code runs (imported first by the root layout) and taken out of the address
 * bar (the create-password screen does the same for the router's copy), so it doesn't stay in the browser
 * history. It is kept for this tab only, so that refreshing the page doesn't lose it.
 */
import { Platform } from "react-native";

const KEY = "origin.password-link";
const onWeb = Platform.OS === "web" && typeof window !== "undefined" && !!window.location;

function capture(): boolean {
  const { pathname, search, hash } = window.location;
  const token = pathname.replace(/\/$/, "") === "/create-password" ? new URLSearchParams(hash.slice(1)).get("token") : null;
  if (!token) return false;
  sessionStorage.setItem(KEY, token);
  window.history.replaceState(window.history.state, "", pathname + search);
  return true;
}

if (onWeb) {
  capture();
  // A second link pasted into a tab that is already on the page changes only the part after "#".
  window.addEventListener("hashchange", () => { if (capture()) window.location.reload(); });
}

export const passwordLink = {
  token: (): string | null => (onWeb ? sessionStorage.getItem(KEY) : null),
  clear: () => { if (onWeb) sessionStorage.removeItem(KEY); },
};
