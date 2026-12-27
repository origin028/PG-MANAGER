import { createContext, useContext } from "react";
import { Platform, useWindowDimensions } from "react-native";

/** Desktop browser layout: sidebar navigation and wider content. Phones and tablets keep the app layout. */
export function useWide() {
  const { width } = useWindowDimensions();
  return Platform.OS === "web" && width >= 1024;
}
export const CONTENT_MAX = 1080;

/** True inside sign-in columns and sheets, where controls should fill the width even on desktop. */
export const NarrowContext = createContext(false);
/** Desktop page area: buttons and fields keep a sensible width instead of stretching across it. */
export function useRoomy() {
  const narrow = useContext(NarrowContext);
  return useWide() && !narrow;
}

/** Largest system text size we follow. Text keeps growing with the phone's setting up to this,
 * then stops, so very large settings stay readable without breaking rows and tab bars. */
export const MAX_FONT_SCALE = 1.6;

/** The phone's text-size setting (1 = default), capped at MAX_FONT_SCALE. Always 1 on the web,
 * where the browser zooms the whole page instead. */
export function useFontScale() {
  const { fontScale } = useWindowDimensions();
  return Math.min(Math.max(fontScale || 1, 1), MAX_FONT_SCALE);
}

/** Phone rows with several fixed columns switch to a stacked card layout when they would not
 * fit: large system text, or a very narrow window (such as a browser zoomed to 200%). */
export function useStacked() {
  const { width } = useWindowDimensions();
  const scale = useFontScale();
  return !useWide() && (scale >= 1.3 || width < 340);
}
