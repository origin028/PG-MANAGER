import * as LocalAuthentication from "expo-local-authentication";
import { Tabs } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { AppState, Platform, Text, View } from "react-native";
import { Bed, DotsThreeOutline, House, LockSimple, Users, Wallet } from "phosphor-react-native";
import { tabIcon, tabLabel, useTabBarBase } from "@/components/tab-icon";
import { Button } from "@/components/ui";
import { api } from "@/lib/api";
import { useWide } from "@/lib/layout";
import { useProperties } from "@/lib/owner";
import { color, space, type } from "@/lib/theme";

/** Face ID / fingerprint lock: the owner's phone holds every resident's data. Re-locks after backgrounding. */
async function authenticate(): Promise<boolean> {
  const available = (await LocalAuthentication.hasHardwareAsync()) && (await LocalAuthentication.isEnrolledAsync());
  if (!available) return true; // no biometrics on this phone: the signed-in session is the protection
  return (await LocalAuthentication.authenticateAsync({ promptMessage: "Unlock Smart Group PGs" })).success;
}

function useBiometricLock() {
  const [locked, setLocked] = useState(Platform.OS !== "web");
  const unlock = useCallback(() => {
    authenticate().then((ok) => { if (ok) setLocked(false); });
  }, []);
  useEffect(() => {
    if (Platform.OS === "web") return;
    let alive = true;
    authenticate().then((ok) => { if (alive && ok) setLocked(false); });
    const sub = AppState.addEventListener("change", (st) => { if (st === "background") setLocked(true); });
    return () => { alive = false; sub.remove(); };
  }, []);
  return { locked, unlock };
}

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
  const { locked, unlock } = useBiometricLock();
  const wide = useWide();
  const { current } = useProperties();
  const counts = useTabCounts(current);
  const tabBarBase = useTabBarBase();
  if (locked) {
    return (
      <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: space(4), backgroundColor: color.bg, padding: space(8) }}>
        <LockSimple size={48} color={color.ink} weight="light" />
        <Text style={[type.h2, { color: color.ink }]}>Locked</Text>
        <Button title="Unlock" onPress={unlock} style={{ alignSelf: "stretch" }} />
      </View>
    );
  }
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
      <Tabs.Screen name="index" options={{ title: "Home", tabBarIcon: icon(House), tabBarLabel: tabLabel("Home") }} />
      <Tabs.Screen name="residents" options={{ title: "Residents", tabBarIcon: icon(Users), tabBarBadge: counts.signups || undefined, tabBarLabel: tabLabel("Residents") }} />
      <Tabs.Screen name="rooms" options={{ title: "Rooms", tabBarIcon: icon(Bed), tabBarLabel: tabLabel("Rooms") }} />
      <Tabs.Screen name="money" options={{ title: "Payments", tabBarIcon: icon(Wallet), tabBarLabel: tabLabel("Payments") }} />
      <Tabs.Screen name="more" options={{ title: "More", tabBarIcon: icon(DotsThreeOutline), tabBarLabel: tabLabel("More") }} />
    </Tabs>
  );
}
