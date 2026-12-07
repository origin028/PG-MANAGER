import { setWebTheme } from "./fx";
/**
 * Smart Group PGs design tokens, shared with the website: neutral off-white + near-black ink,
 * with ONE brand accent (the leaf green from the logo) for primary actions and the active state.
 */
const LIGHT = {
  bg: "#f5f5f1",
  card: "#fdfdfb",
  cream: "#ebebe5",
  ink: "#121310",
  ink2: "#3f413b",
  ink3: "#62655d",
  line: "#e0e0d8",
  accent: "#2f6b47",
  accentSoft: "#e3ede5",
  onAccent: "#fdfdfb",
  ok: "#1f7a4d",
  okBg: "#e6f3ec",
  warn: "#9a5b00",
  warnBg: "#fbf0dc",
  bad: "#b3261e",
  badBg: "#fbe7e5",
};

const DARK = {
  bg: "#141311",
  card: "#1f1d19",
  cream: "#2a2722",
  ink: "#f5f2ea",
  ink2: "#d8d3c8",
  ink3: "#938c7e",
  line: "#33302a",
  accent: "#5fae7f",
  accentSoft: "#1d3326",
  onAccent: "#0f1a13",
  ok: "#3fae76",
  okBg: "#1b3328",
  warn: "#d59a3c",
  warnBg: "#3a2e16",
  bad: "#e0564c",
  badBg: "#3a1e1b",
};

/** Mutable in place (not reassigned) so every `color.x` read across the app stays live;
 * `setThemeMode` below mutates these same keys, and the root layout force-remounts the
 * tree on toggle so every component re-reads the fresh values. See lib/theme-context.tsx. */
export const color: typeof LIGHT = { ...LIGHT };

export function setThemeMode(mode: "light" | "dark") {
  Object.assign(color, mode === "dark" ? DARK : LIGHT);
  setWebTheme(mode);
}

/** Fixed regardless of theme — for the handful of branded "always-black" hero cards (rent
 * due, beds overview, payments summary...) and the text/icons inside them. These must stay
 * black-with-white-text in both themes, not invert like color.ink/color.bg do: their text
 * was written assuming a guaranteed-black background, so making the card itself theme-
 * reactive (as it used to be, via color.ink) silently broke contrast in dark mode. */
export const brandBlack = "#121310";
export const onBrandBlack = "#fdfdfb";

/** Soft accent pairs [background, foreground] for icon tiles and highlights. Used sparingly next to the ink/off-white brand; green is the brand leaf. */
export const tint = {
  green: ["#e3ede5", "#2f6b47"],
  amber: ["#fcefd9", "#9a5b00"],
  rose: ["#fbe5e3", "#b3261e"],
  blue: ["#e4edfb", "#2457a6"],
  violet: ["#eee8fb", "#5b3fa8"],
  teal: ["#dff3f1", "#16756b"],
  sand: ["#ebebe5", "#3f413b"],
} as const;
export type Tint = keyof typeof tint;

/** Soft card shadow (iOS/web) + elevation (Android). */
export const shadow = {
  shadowColor: "#121310",
  shadowOpacity: 0.07,
  shadowRadius: 14,
  shadowOffset: { width: 0, height: 4 },
  elevation: 2,
} as const;

export const radius = { sm: 12, md: 18, lg: 26, pill: 999 } as const;
export const space = (n: number) => n * 4;

/** iOS uses SF Pro automatically (system font); Android uses Roboto. Weights tuned per platform. */
export const type = {
  hero: { fontSize: 40, lineHeight: 42, fontWeight: "700", letterSpacing: -1.6 },
  h1: { fontSize: 30, lineHeight: 34, fontWeight: "700", letterSpacing: -1 },
  h2: { fontSize: 22, lineHeight: 27, fontWeight: "600", letterSpacing: -0.5 },
  body: { fontSize: 16, lineHeight: 22, fontWeight: "400" },
  small: { fontSize: 13, lineHeight: 18, fontWeight: "400" },
  label: { fontSize: 14, lineHeight: 18, fontWeight: "600" },
} as const;

export const rupees = (n: number | null | undefined) => {
  const v = Number(n ?? 0);
  return `${v < 0 ? "-" : ""}₹${Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
};
