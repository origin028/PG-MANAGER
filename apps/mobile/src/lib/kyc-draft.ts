/** Local-only draft of the "Finish your KYC" form, so closing the app mid-fill and reopening it
 * picks back up where they left off, instead of starting over. Never sent anywhere; cleared once
 * the real submission succeeds. Scoped by phone so a different resident on the same device/browser
 * never sees someone else's half-finished draft, and wiped on sign-out (lib/cleanup.ts). On the web it lives
 * in sessionStorage, so ID numbers never outlive the browser tab even if sign-out is skipped. */
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";

const KEY = "origin.kycDraft";

export type KycDraft = { phone: string; step: number; fields: Record<string, string> };

async function readRaw(): Promise<string | null> {
  try {
    return Platform.OS === "web" ? (globalThis.sessionStorage?.getItem(KEY) ?? null) : await SecureStore.getItemAsync(KEY);
  } catch {
    return null;
  }
}

export async function loadKycDraft(phone: string): Promise<KycDraft | null> {
  const raw = await readRaw();
  if (!raw) return null;
  try {
    const draft = JSON.parse(raw) as KycDraft;
    return draft.phone === phone ? draft : null;
  } catch {
    return null;
  }
}

export async function saveKycDraft(draft: KycDraft): Promise<void> {
  try {
    const raw = JSON.stringify(draft);
    if (Platform.OS === "web") globalThis.sessionStorage?.setItem(KEY, raw);
    else await SecureStore.setItemAsync(KEY, raw);
  } catch {
    // best-effort only -- a failed draft save must never block filling out the form
  }
}

export async function clearKycDraft(): Promise<void> {
  try {
    if (Platform.OS === "web") globalThis.sessionStorage?.removeItem(KEY);
    else await SecureStore.deleteItemAsync(KEY);
  } catch {}
}
