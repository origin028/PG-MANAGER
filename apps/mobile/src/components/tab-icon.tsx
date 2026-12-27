import { type ComponentType } from "react";
import { Text, useWindowDimensions } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useFontScale } from "@/lib/layout";
import { color } from "@/lib/theme";

/** Tab labels follow the system text size only this far: five labels share one phone width. */
const TAB_LABEL_MAX_SCALE = 1.3;
/** Below this many points per tab (a browser zoomed to 200% on a phone) labels cannot fit at any
 * readable size, so the bar shows icons only. Each tab keeps its name for screen readers. */
const MIN_TAB_WIDTH_FOR_LABEL = 56;
const TABS = 5;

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
    const { width } = useWindowDimensions();
    if (width / TABS < MIN_TAB_WIDTH_FOR_LABEL) return null;
    return (
      // Up to two lines (never clipped) for longer Kannada/Hindi labels; growth capped so the bar stays usable.
      <Text numberOfLines={2} maxFontSizeMultiplier={TAB_LABEL_MAX_SCALE}
        style={{ fontSize: 11, lineHeight: 14, textAlign: "center", fontWeight: focused ? "600" : "500", color: c as string, marginTop: 2 }}>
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
  const { width } = useWindowDimensions();
  const bottom = Math.max(8, insets.bottom);
  // The label line (~16 at default size) grows with the system text size, up to its cap.
  const labelGrowth = Math.ceil(16 * (Math.min(useFontScale(), TAB_LABEL_MAX_SCALE) - 1));
  const iconsOnly = width / TABS < MIN_TAB_WIDTH_FOR_LABEL;
  return { backgroundColor: color.card, borderTopColor: color.line, paddingTop: 8, paddingBottom: bottom, height: (iconsOnly ? 44 : 58 + labelGrowth) + bottom };
}
