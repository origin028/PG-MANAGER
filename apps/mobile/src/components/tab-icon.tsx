import { useEffect, useState, type ComponentType } from "react";
import { Animated, Platform, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { color } from "@/lib/theme";

type IconC = ComponentType<{ size?: number; color?: string; weight?: "regular" | "fill" }>;

/** Tab bar icon that pops when selected and sits on a soft pill. */
export function tabIcon(I: IconC) {
  function TabIcon({ color: c, focused }: { color: unknown; focused: boolean }) {
    const [v] = useState(() => new Animated.Value(focused ? 1 : 0));
    useEffect(() => {
      Animated.spring(v, { toValue: focused ? 1 : 0, useNativeDriver: Platform.OS !== "web", speed: 18, bounciness: 14 }).start();
    }, [focused, v]);
    return (
      <View style={{ alignItems: "center", justifyContent: "center", width: 56, height: 30 }}>
        <Animated.View style={{ position: "absolute", width: 56, height: 30, borderRadius: 15, backgroundColor: color.card, opacity: v, transform: [{ scaleX: v.interpolate({ inputRange: [0, 1], outputRange: [0.5, 1] }) }] }} />
        <Animated.View style={{ transform: [{ scale: v.interpolate({ inputRange: [0, 1], outputRange: [1, 1.12] }) }] }}>
          <I size={23} color={c as string} weight={focused ? "fill" : "regular"} />
        </Animated.View>
      </View>
    );
  }
  return TabIcon;
}

/** Renders the tab's own label instead of letting react-navigation's web build size it --
 * on React Native Web that wrapper computes to `height: 0; overflow: hidden`, so the label
 * text exists in the DOM but is always invisible (confirmed live: tabs showed icons with no
 * text under them at all). */
export function tabLabel(title: string) {
  function TabLabel({ color: c, focused }: { color: unknown; focused: boolean }) {
    return (
      <Text style={{ fontSize: 11, fontWeight: focused ? "700" : "600", color: c as string, marginTop: 2 }}>
        {title}
      </Text>
    );
  }
  return TabLabel;
}

/** A hook (not a static object) so it reads the live `color` at render time — needed for the
 * light/dark toggle in lib/theme-context.tsx to actually reach the tab bar — and so padding
 * tracks the REAL bottom safe-area inset instead of a flat guess. Deliberately no explicit
 * `height`: a fixed height tuned for an iPhone's home-indicator inset (~34) left a dead gap
 * on web/Android where that inset is ~0, and a smaller fixed height that accounted for the
 * inset then clipped the icon+label content itself on platforms with no inset (both were
 * guesses at a number react-navigation already sizes correctly from content + padding once
 * you stop overriding height). Call this at the top of each *Tabs component (unconditionally
 * — it's a hook), not inside a ternary. */
export function useTabBarBase() {
  const insets = useSafeAreaInsets();
  return { backgroundColor: color.bg, borderTopColor: color.line, paddingTop: 8, paddingBottom: Math.max(8, insets.bottom) };
}
