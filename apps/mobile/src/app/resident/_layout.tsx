import { Tabs } from "expo-router";
import { ChatCircleDots, ForkKnife, House, UserCircle, Wallet } from "@/components/icons";
import { tabIcon, tabLabel, useTabBarBase } from "@/components/tab-icon";
import { useI18n } from "@/lib/i18n";
import { useWide } from "@/lib/layout";
import { color } from "@/lib/theme";

export default function ResidentTabs() {
  const wide = useWide();
  const tabBarBase = useTabBarBase();
  const { t } = useI18n();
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
      <Tabs.Screen name="index" options={{ title: t("tabs.home"), tabBarIcon: tabIcon(House), tabBarLabel: tabLabel(t("tabs.home")), tabBarAccessibilityLabel: t("tabs.home") }} />
      <Tabs.Screen name="pay" options={{ title: t("tabs.rent"), tabBarIcon: tabIcon(Wallet), tabBarLabel: tabLabel(t("tabs.rent")), tabBarAccessibilityLabel: t("tabs.rent") }} />
      <Tabs.Screen name="food" options={{ title: t("tabs.food"), tabBarIcon: tabIcon(ForkKnife), tabBarLabel: tabLabel(t("tabs.food")), tabBarAccessibilityLabel: t("tabs.food") }} />
      <Tabs.Screen name="help" options={{ title: t("tabs.help"), tabBarIcon: tabIcon(ChatCircleDots), tabBarLabel: tabLabel(t("tabs.help")), tabBarAccessibilityLabel: t("tabs.help") }} />
      <Tabs.Screen name="me" options={{ title: t("tabs.profile"), tabBarIcon: tabIcon(UserCircle), tabBarLabel: tabLabel(t("tabs.profile")), tabBarAccessibilityLabel: t("tabs.profile") }} />
    </Tabs>
  );
}
