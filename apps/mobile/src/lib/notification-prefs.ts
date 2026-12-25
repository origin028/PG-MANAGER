/**
 * Local persistence for Resident Notification Preferences (synced with /resident/settings when
 * supported by the backend) plus a real Food Menu change tracker (never fabricates entries).
 */
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import { api } from "./api";

export type NotificationPrefs = {
  rent_notifications: boolean;
  admin_notices: boolean;
  complaint_solved: boolean;
};

export const DEFAULT_PREFS: NotificationPrefs = {
  rent_notifications: true,
  admin_notices: true,
  complaint_solved: true,
};

const PREFS_KEY = "resident_notif_prefs_v1";
const MENU_SNAP_KEY = "resident_menu_snapshot_v1";

type MenuSnapshot = {
  signature: string;
  updated_at: string;
  summary: string;
};

async function readItem(key: string): Promise<string | null> {
  try {
    if (Platform.OS === "web") return globalThis.localStorage?.getItem(key) ?? null;
    return await SecureStore.getItemAsync(key);
  } catch {
    return null;
  }
}

async function writeItem(key: string, value: string): Promise<void> {
  try {
    if (Platform.OS === "web") globalThis.localStorage?.setItem(key, value);
    else await SecureStore.setItemAsync(key, value);
  } catch {
    /* ignore storage errors */
  }
}

export async function loadNotificationPrefs(): Promise<NotificationPrefs> {
  const raw = await readItem(PREFS_KEY);
  let local: NotificationPrefs = { ...DEFAULT_PREFS };
  if (raw) {
    try {
      const parsed = JSON.parse(raw) as Partial<NotificationPrefs>;
      local = {
        rent_notifications: typeof parsed.rent_notifications === "boolean" ? parsed.rent_notifications : true,
        admin_notices: typeof parsed.admin_notices === "boolean" ? parsed.admin_notices : true,
        complaint_solved: typeof parsed.complaint_solved === "boolean" ? parsed.complaint_solved : true,
      };
    } catch {
      /* keep defaults */
    }
  }
  try {
    const server = await api<Partial<NotificationPrefs>>("/resident/settings");
    const merged: NotificationPrefs = {
      rent_notifications: typeof server.rent_notifications === "boolean" ? server.rent_notifications : local.rent_notifications,
      admin_notices: typeof server.admin_notices === "boolean" ? server.admin_notices : local.admin_notices,
      complaint_solved: typeof server.complaint_solved === "boolean" ? server.complaint_solved : local.complaint_solved,
    };
    await writeItem(PREFS_KEY, JSON.stringify(merged));
    return merged;
  } catch {
    return local;
  }
}

export async function saveNotificationPrefs(prefs: NotificationPrefs): Promise<NotificationPrefs> {
  await writeItem(PREFS_KEY, JSON.stringify(prefs));
  try {
    await api("/resident/settings", { method: "PATCH", json: prefs });
  } catch {
    /* backend may not support notification prefs yet; local persistence already succeeded */
  }
  return prefs;
}

type MealLike = { day_of_week?: string; meal_type: string; dishes: string[]; start_time?: string; end_time?: string; updated_at?: string };

/**
 * Compares the live food menu from /resident/food-menu against the last seen snapshot on this
 * device. Only returns a notification entry when real menu content has changed (or when the
 * backend provides an explicit updated_at timestamp). Never creates fake notifications.
 */
export async function detectFoodMenuChange(menuByDay: Record<string, MealLike[]> | undefined | null): Promise<{ id: string; title: string; body: string; date: string } | null> {
  if (!menuByDay) return null;
  const days = Object.keys(menuByDay).sort();
  if (!days.length) return null;

  const lines: string[] = [];
  let latestServerUpdate: string | null = null;
  for (const d of days) {
    const meals = [...(menuByDay[d] ?? [])].sort((a, b) => a.meal_type.localeCompare(b.meal_type));
    for (const m of meals) {
      if (m.updated_at && (!latestServerUpdate || m.updated_at > latestServerUpdate)) latestServerUpdate = m.updated_at;
      const dishStr = [...(m.dishes ?? [])].sort().join(",");
      lines.push(`${d}|${m.meal_type}|${m.start_time ?? ""}|${m.end_time ?? ""}|${dishStr}`);
    }
  }
  if (!lines.length) return null;

  const signature = lines.join(";");
  const raw = await readItem(MENU_SNAP_KEY);
  let prev: MenuSnapshot | null = null;
  if (raw) {
    try {
      prev = JSON.parse(raw) as MenuSnapshot;
    } catch {
      prev = null;
    }
  }

  if (latestServerUpdate) {
    await writeItem(MENU_SNAP_KEY, JSON.stringify({ signature, updated_at: latestServerUpdate, summary: "Food menu was updated by your PG." }));
    return {
      id: `menu-${latestServerUpdate}`,
      title: "Food menu updated",
      body: "Your PG updated the weekly food menu. Tap to view dishes and meal timings.",
      date: latestServerUpdate,
    };
  }

  if (!prev) {
    // Baseline snapshot on first load — do not invent a fake change notification.
    await writeItem(MENU_SNAP_KEY, JSON.stringify({ signature, updated_at: new Date().toISOString(), summary: "" }));
    return null;
  }

  if (prev.signature !== signature) {
    const now = new Date().toISOString();
    const changedMeals = lines.filter((l) => !prev!.signature.includes(l));
    const dayHint = changedMeals[0]?.split("|")[0];
    const dayNice = dayHint ? dayHint.charAt(0) + dayHint.slice(1).toLowerCase() : "weekly";
    const summary = `Your PG updated the ${dayNice} food menu. Tap to see the latest dishes and timings.`;
    await writeItem(MENU_SNAP_KEY, JSON.stringify({ signature, updated_at: now, summary }));
    return {
      id: `menu-${now.slice(0, 13)}-${changedMeals.length}`,
      title: "Food menu changed",
      body: summary,
      date: now,
    };
  }

  if (prev.summary) {
    return {
      id: `menu-${prev.updated_at.slice(0, 13)}`,
      title: "Food menu changed",
      body: prev.summary,
      date: prev.updated_at,
    };
  }
  return null;
}
