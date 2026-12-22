/** Where the Privacy Policy and Terms live (the landing website, apps/web), and which version the
 * resident agrees to before sending ID photos. Bump POLICY_VERSION whenever either page changes:
 * the server stores it with the time they ticked the box. Keep it equal to apps/web/src/lib/legal.ts. */
import { Linking, Platform } from "react-native";

export const POLICY_VERSION = "2026-12-draft";

export const WEBSITE_URL = (process.env.EXPO_PUBLIC_WEBSITE_URL ?? "").replace(/\/$/, "");
export const PRIVACY_URL = WEBSITE_URL ? `${WEBSITE_URL}/privacy` : "";
export const TERMS_URL = WEBSITE_URL ? `${WEBSITE_URL}/terms` : "";
export const DELETE_ACCOUNT_URL = WEBSITE_URL ? `${WEBSITE_URL}/delete-account` : "";

export function openLegal(url: string) {
  if (!url) return;
  if (Platform.OS === "web") window.open(url, "_blank", "noopener,noreferrer");
  else Linking.openURL(url).catch(() => {});
}
