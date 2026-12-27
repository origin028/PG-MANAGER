import { type ComponentType } from "react";
import { Text } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { color } from "@/lib/theme";

type IconC = ComponentType<{ size?: number; color?: string; weight?: "regular" | "fill" }>;

/** Tab bar icon: filled in the accent colour when selected. */
export function tabIcon(I: IconC) {
  function TabIcon({ color: c, focused }: { color: unknown; focused: boolean }) {
    return <I size={24} color={c as string} weight={focused ? "fill" : "regular"} />;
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
      // Wraps to a second line (never clips) for longer Kannada/Hindi labels.
      <Text numberOfLines={2} style={{ fontSize: 11, lineHeight: 14, textAlign: "center", fontWeight: focused ? "600" : "500", color: c as string, marginTop: 2 }}>
        {title}
      </Text>
    );
  }
  return TabLabel;
}

/** A hook (not a static object) so it reads the live `color` at render time (needed for the
 * light/dark toggle) and so padding tracks the real bottom safe-area inset. The height MUST be
 * explicit: react-navigation otherwise fixes the bar at 49px + inset regardless of content, and
 * with 8px padding top and bottom that left ~33px for a 30px icon pill plus its label, so the
 * labels were cut off on phones (seen live on Android Chrome). 66 = 8 top + 30 icon + 2 gap +
 * ~16 label + 8 bottom, grown by whatever home-indicator inset the device has. Call this at the
 * top of each *Tabs component (unconditionally; it's a hook), not inside a ternary. */
export function useTabBarBase() {
  const insets = useSafeAreaInsets();
  const bottom = Math.max(8, insets.bottom);
  return { backgroundColor: color.card, borderTopColor: color.line, paddingTop: 8, paddingBottom: bottom, height: 58 + bottom };
}
