import { Tabs } from "expo-router";
import { ChatCircleDots, ForkKnife, House, UserCircle, Wallet } from "phosphor-react-native";
import { tabIcon, tabLabel, useTabBarBase } from "@/components/tab-icon";
import { useWide } from "@/lib/layout";
import { color } from "@/lib/theme";

export default function ResidentTabs() {
  const wide = useWide();
  const tabBarBase = useTabBarBase();
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: color.accent,
        tabBarInactiveTintColor: color.ink3,
        tabBarStyle: wide ? { display: "none" } : tabBarBase,
        tabBarLabelStyle: { fontSize: 11, fontWeight: "600" },
        sceneStyle: { backgroundColor: color.bg },
        animation: "none",
      }}
    >
      <Tabs.Screen name="index" options={{ title: "Home", tabBarIcon: tabIcon(House), tabBarLabel: tabLabel("Home") }} />
      <Tabs.Screen name="pay" options={{ title: "Rent", tabBarIcon: tabIcon(Wallet), tabBarLabel: tabLabel("Rent") }} />
      <Tabs.Screen name="food" options={{ title: "Food", tabBarIcon: tabIcon(ForkKnife), tabBarLabel: tabLabel("Food") }} />
      <Tabs.Screen name="help" options={{ title: "Help", tabBarIcon: tabIcon(ChatCircleDots), tabBarLabel: tabLabel("Help") }} />
      <Tabs.Screen name="me" options={{ title: "Profile", tabBarIcon: tabIcon(UserCircle), tabBarLabel: tabLabel("Profile") }} />
    </Tabs>
  );
}
