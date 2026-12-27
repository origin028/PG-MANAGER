import { Tabs } from "expo-router";
import { ChartBar, ForkKnife, Scan } from "@/components/icons";
import { tabIcon, tabLabel, useTabBarBase } from "@/components/tab-icon";
import { useWide } from "@/lib/layout";
import { color } from "@/lib/theme";

const icon = tabIcon;

export default function KitchenTabs() {
  const wide = useWide();
  const tabBarBase = useTabBarBase();
  return (
    <Tabs screenOptions={{
      headerShown: false,
      tabBarActiveTintColor: color.accent,
      tabBarInactiveTintColor: color.ink3,
      tabBarStyle: wide ? { display: "none" } : tabBarBase,
      tabBarLabelStyle: { fontSize: 11, fontWeight: "600" },
      sceneStyle: { backgroundColor: color.bg },
      animation: "none",
    }}>
      <Tabs.Screen name="index" options={{ title: "Scan", tabBarIcon: icon(Scan), tabBarLabel: tabLabel("Scan"), tabBarAccessibilityLabel: "Scan" }} />
      <Tabs.Screen name="today" options={{ title: "Today", tabBarIcon: icon(ChartBar), tabBarLabel: tabLabel("Today"), tabBarAccessibilityLabel: "Today" }} />
      <Tabs.Screen name="menu" options={{ title: "Menu", tabBarIcon: icon(ForkKnife), tabBarLabel: tabLabel("Menu"), tabBarAccessibilityLabel: "Menu" }} />
    </Tabs>
  );
}
