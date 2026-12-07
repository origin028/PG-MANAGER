import { requireOptionalNativeModule } from "expo-modules-core";

export type InstalledUpiApp = {
  packageName: string;
  appName: string;
};

export type UpiIntentNativeResult = {
  launched: boolean;
  resultCode?: number;
  status: "SUCCESS" | "FAILURE" | "SUBMITTED" | "PENDING" | "CANCELLED" | "NO_UPI_APP" | "LAUNCH_ERROR" | "UNKNOWN";
  txnRef?: string | null;
  upiTxnId?: string | null;
  approvalRefNo?: string | null;
  responseCode?: string | null;
  rawResponse?: string | null;
  appPackage?: string | null;
  usedChooser?: boolean;
  fallbackUsed?: boolean;
  isIncomplete?: boolean;
  errorCode?: string | null;
  message?: string | null;
};

type UpiIntentNativeModule = {
  getInstalledUpiAppsAsync(): Promise<InstalledUpiApp[]>;
  launchUpiIntentAsync(uri: string, packageName: string | null, chooserTitle: string | null): Promise<UpiIntentNativeResult>;
};

const NativeUpiIntent = requireOptionalNativeModule<UpiIntentNativeModule>("UpiIntent");

export function hasNativeUpiIntentModule(): boolean {
  return NativeUpiIntent != null;
}

export async function getInstalledUpiAppsAsync(): Promise<InstalledUpiApp[]> {
  if (!NativeUpiIntent?.getInstalledUpiAppsAsync) return [];
  try {
    const apps = await NativeUpiIntent.getInstalledUpiAppsAsync();
    return Array.isArray(apps) ? apps : [];
  } catch {
    return [];
  }
}

export async function launchUpiIntentAsync(
  uri: string,
  packageName?: string | null,
  chooserTitle?: string | null,
): Promise<UpiIntentNativeResult | null> {
  if (!NativeUpiIntent?.launchUpiIntentAsync) return null;
  return NativeUpiIntent.launchUpiIntentAsync(uri, packageName ?? null, chooserTitle ?? "Pay with UPI");
}
