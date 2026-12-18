/**
 * Phone alerts for owners (new sign-ups, KYC sent, access paused).
 * Registers this phone with the API so the server can send Expo push notifications, and opens the
 * right screen when an alert is tapped. Silently does nothing on the web, on simulators, when the
 * owner says no, or before the app is linked to an Expo (EAS) project.
 *
 * expo-notifications is dynamically imported (not a static top-level import) specifically so its
 * own module-level side effect -- which calls addPushTokenListener() unconditionally the instant
 * the module loads, regardless of any Platform.OS check here -- never runs on web at all. That
 * side effect is what logs "Listening to push token changes is not yet fully supported on web"
 * on every single page load.
 */
import Constants from "expo-constants";
import { router } from "expo-router";
import { Platform } from "react-native";
import { api } from "./api";

let registered = false;
let pushToken: string | null = null;
let tapListener: { remove: () => void } | null = null;
let epoch = 0; // bumped on sign-out, so a registration still in flight stops

/** This phone's push token, sent with sign-out so the server stops alerting this phone. */
export const ownerPushToken = () => pushToken;

/**
 * Sign-out: stop this phone getting the last owner's alerts. Dropping the phone's own push
 * registration works even when the session has expired or the server can't be reached; signing in
 * again registers afresh.
 */
export async function forgetOwnerPhone(): Promise<void> {
  epoch++;
  registered = false;
  pushToken = null;
  tapListener?.remove();
  tapListener = null;
  if (Platform.OS === "web") return;
  const Notifications = await import("expo-notifications");
  await Promise.allSettled([
    Notifications.dismissAllNotificationsAsync(), // alerts on the lock screen name residents
    Notifications.setBadgeCountAsync(0),
    Notifications.unregisterForNotificationsAsync(),
  ]);
}

export async function registerOwnerPhone(): Promise<void> {
  if (registered || Platform.OS === "web") return;
  const started = epoch;
  try {
    const [Device, Notifications] = await Promise.all([import("expo-device"), import("expo-notifications")]);
    if (!Device.isDevice) return;
    Notifications.setNotificationHandler({
      handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: true }),
    });
    if (Platform.OS === "android") {
      await Notifications.setNotificationChannelAsync("alerts", { name: "Alerts", importance: Notifications.AndroidImportance.HIGH });
    }
    const current = await Notifications.getPermissionsAsync();
    const granted = current.granted || (await Notifications.requestPermissionsAsync()).granted;
    if (!granted) return;
    const projectId = Constants.expoConfig?.extra?.eas?.projectId ?? Constants.easConfig?.projectId;
    if (!projectId) return; // set up once the Expo/EAS project exists (see docs/DEPLOY.md)
    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    if (started !== epoch) return;
    pushToken = token;
    await api("/notifications/device-token", { method: "POST", json: { device_token: token, platform: Platform.OS, device_name: Device.deviceName ?? undefined } });
    if (started !== epoch) return;
    tapListener?.remove();
    tapListener = Notifications.addNotificationResponseReceivedListener((r) => {
      const link = r.notification.request.content.data?.link;
      if (typeof link === "string" && link.startsWith("/")) router.push(link as never);
    });
    registered = true;
  } catch {
    // Alerts still appear in the in-app inbox (bell) even without push.
  }
}
