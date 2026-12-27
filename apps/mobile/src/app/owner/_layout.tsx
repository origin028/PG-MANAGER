import { Tabs } from "expo-router";
import { useEffect, useState } from "react";
import { AppState } from "react-native";
import { Bed, DotsThreeOutline, House, Users, Wallet } from "@/components/icons";
import { tabIcon, tabLabel, useTabBarBase } from "@/components/tab-icon";
import { api } from "@/lib/api";
import { useWide } from "@/lib/layout";
import { useProperties } from "@/lib/owner";
import { color } from "@/lib/theme";

const icon = tabIcon;

/** Small counts for the tab bar badges; refreshed every minute and when the app comes back.
 * property_id is required server-side, so this waits for the shared selected-PG property (the
 * same one owner/residents.tsx already scopes this exact call to) instead of 422ing forever. */
function useTabCounts(propertyId: string | null) {
  const [n, setN] = useState({ signups: 0 });
  useEffect(() => {
    if (!propertyId) return;
    let alive = true;
    const load = () => api<{ items?: unknown[] } | unknown[]>(`/residents/pending-approvals?property_id=${propertyId}`)
      .then((d) => { if (alive) setN({ signups: (Array.isArray(d) ? d : d.items ?? []).length }); }).catch(() => {});
    load();
    const t = setInterval(load, 60_000);
    const sub = AppState.addEventListener("change", (st) => { if (st === "active") load(); });
    return () => { alive = false; clearInterval(t); sub.remove(); };
  }, [propertyId]);
  return n;
}

export default function OwnerTabs() {
  const wide = useWide();
  const { current } = useProperties();
  const counts = useTabCounts(current);
  const tabBarBase = useTabBarBase();
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: color.accent,
        tabBarInactiveTintColor: color.ink3,
        tabBarStyle: wide ? { display: "none" } : tabBarBase,
        tabBarBadgeStyle: { backgroundColor: color.bad, fontSize: 10, fontWeight: "700" },
        tabBarLabelStyle: { fontSize: 11, fontWeight: "600" },
        sceneStyle: { backgroundColor: color.bg },
        animation: "none",
      }}
    >
      <Tabs.Screen name="index" options={{ title: "Home", tabBarIcon: icon(House), tabBarLabel: tabLabel("Home"), tabBarAccessibilityLabel: "Home" }} />
      <Tabs.Screen name="residents" options={{ title: "Residents", tabBarIcon: icon(Users), tabBarBadge: counts.signups || undefined, tabBarLabel: tabLabel("Residents"), tabBarAccessibilityLabel: "Residents" }} />
      <Tabs.Screen name="rooms" options={{ title: "Rooms", tabBarIcon: icon(Bed), tabBarLabel: tabLabel("Rooms"), tabBarAccessibilityLabel: "Rooms" }} />
      <Tabs.Screen name="money" options={{ title: "Payments", tabBarIcon: icon(Wallet), tabBarLabel: tabLabel("Payments"), tabBarAccessibilityLabel: "Payments" }} />
      <Tabs.Screen name="more" options={{ title: "More", tabBarIcon: icon(DotsThreeOutline), tabBarLabel: tabLabel("More"), tabBarAccessibilityLabel: "More" }} />
    </Tabs>
  );
}
