/**
 * The only place that turns a stored phone number into a link. Numbers come from other people
 * (a resident can edit their own), so anything that is not a plain Indian number gives null and
 * the caller hides its button: "*21*...#" codes, pauses, letters and premium-rate lines included.
 */
import { Linking, Platform } from "react-native";

/** 10-digit national number (mobile, or landline with its area code), or null. */
export function cleanPhone(phone?: string | null): string | null {
  const s = (phone ?? "").replace(/[\s().-]/g, "");
  const n = s.match(/^(?:\+91|91|0)?([1-9]\d{9})$/)?.[1];
  return n && !/^(186|190)/.test(n) ? n : null;
}

export function telUrl(phone?: string | null): string | null {
  const n = cleanPhone(phone);
  return n && `tel:+91${n}`;
}

/** WhatsApp runs on mobile numbers only, so landlines give null. */
export function whatsappUrl(phone: string | null | undefined, text: string): string | null {
  const n = cleanPhone(phone);
  return n && /^[6-9]/.test(n) ? `https://wa.me/91${n}?text=${encodeURIComponent(text)}` : null;
}

export function callPhone(phone?: string | null) {
  const url = telUrl(phone);
  if (url) Linking.openURL(url).catch(() => {});
}

export function openWhatsapp(phone: string | null | undefined, text: string, onError?: () => void) {
  const url = whatsappUrl(phone, text);
  if (!url) return;
  if (Platform.OS === "web") globalThis.open?.(url, "_blank");
  else Linking.openURL(url).catch(() => onError?.());
}
