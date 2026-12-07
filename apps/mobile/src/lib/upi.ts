import { Linking, Platform } from "react-native";
import {
  getInstalledUpiAppsAsync,
  hasNativeUpiIntentModule,
  launchUpiIntentAsync,
  type InstalledUpiApp,
  type UpiIntentNativeResult,
} from "../../modules/upi-intent";

/**
 * Centralized merchant configuration fallback for display/logging only.
 * The backend `/payments/upi/initiate` and `/payments/upi/config` endpoints remain the
 * authoritative source of payment amounts, transaction references, and NPCI URIs.
 */
export const UPI_MERCHANT_CONFIG = {
  payeeName: (process.env.EXPO_PUBLIC_UPI_NAME ?? "SMART GROUP PG S").trim(),
  payeeVpa: (process.env.EXPO_PUBLIC_UPI_VPA ?? "vyapar.178604511536@hdfcbank").trim(),
  currency: "INR" as const,
} as const;

export type UpiAppOptionInfo = {
  id: "google_pay" | "phonepe" | "navi" | "paytm" | "bhim";
  name: string;
  packageName: string;
  featured: boolean;
};

/**
 * Verified Android package identifiers for direct UPI Intent launching.
 */
export const KNOWN_UPI_APPS: readonly UpiAppOptionInfo[] = [
  { id: "google_pay", name: "Google Pay", packageName: "com.google.android.apps.nbu.paisa.user", featured: true },
  { id: "phonepe", name: "PhonePe", packageName: "com.phonepe.app", featured: true },
  { id: "navi", name: "Navi", packageName: "com.naviapp", featured: true },
  { id: "paytm", name: "Paytm", packageName: "net.one97.paytm", featured: false },
  { id: "bhim", name: "BHIM", packageName: "in.org.npci.upiapp", featured: false },
] as const;

export type UpiLaunchResult =
  | { mode: "native"; outcome: UpiIntentNativeResult }
  | { mode: "linking"; launched: boolean; error?: string };

export async function discoverInstalledUpiApps(): Promise<{
  nativeModuleAvailable: boolean;
  installedApps: InstalledUpiApp[];
}> {
  if (Platform.OS !== "android" || !hasNativeUpiIntentModule()) {
    return { nativeModuleAvailable: false, installedApps: [] };
  }
  const installedApps = await getInstalledUpiAppsAsync();
  return { nativeModuleAvailable: true, installedApps };
}

/**
 * Launches a Direct UPI Intent on Android via the native Activity-result bridge when present
 * (EAS dev/preview/production builds), or falls back safely to Linking for Expo Go.
 * Never alters payment status on client callback alone.
 */
export async function launchDirectUpiIntent(
  upiUri: string,
  packageName?: string | null,
  chooserTitle = "Choose a UPI app to pay",
): Promise<UpiLaunchResult> {
  if (Platform.OS === "android" && hasNativeUpiIntentModule()) {
    const outcome = await launchUpiIntentAsync(upiUri, packageName ?? null, chooserTitle);
    if (outcome) {
      return { mode: "native", outcome };
    }
  }

  if (Platform.OS === "web") {
    return { mode: "linking", launched: false, error: "Direct UPI apps cannot be opened in a web browser." };
  }

  try {
    const canOpen = await Linking.canOpenURL(upiUri);
    if (!canOpen) {
      return { mode: "linking", launched: false, error: "No compatible UPI app is installed on this device." };
    }
    await Linking.openURL(upiUri);
    return { mode: "linking", launched: true };
  } catch (err) {
    return {
      mode: "linking",
      launched: false,
      error: (err as Error)?.message || "Could not launch UPI app.",
    };
  }
}

export function upiAppLabel(packageName?: string | null): string | null {
  if (!packageName) return null;
  const match = KNOWN_UPI_APPS.find((a) => a.packageName === packageName);
  return match ? match.name : packageName;
}
