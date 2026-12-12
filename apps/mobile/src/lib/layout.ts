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
