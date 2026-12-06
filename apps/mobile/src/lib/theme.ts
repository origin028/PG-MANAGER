/** Smart Group PGs mobile design tokens: bright cream + pure black, same as the website. */
const LIGHT = {
  bg: "#fbf8f1",
  card: "#ffffff",
  cream: "#f2ede2",
  ink: "#000000",
  ink2: "#3d3a35",
  ink3: "#7a756c",
  line: "#e9e3d6",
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
}

/** Fixed regardless of theme — for the handful of branded "always-black" hero cards (rent
 * due, beds overview, payments summary...) and the text/icons inside them. These must stay
 * black-with-white-text in both themes, not invert like color.ink/color.bg do: their text
 * was written assuming a guaranteed-black background, so making the card itself theme-
 * reactive (as it used to be, via color.ink) silently broke contrast in dark mode. */
export const brandBlack = "#000000";
export const onBrandBlack = "#ffffff";

/** Soft accent pairs [background, foreground] for icon tiles and highlights. Used sparingly next to the black/cream brand. */
export const tint = {
  green: ["#e3f4ea", "#1f7a4d"],
  amber: ["#fcefd9", "#9a5b00"],
  rose: ["#fbe5e3", "#b3261e"],
  blue: ["#e4edfb", "#2457a6"],
  violet: ["#eee8fb", "#5b3fa8"],
  teal: ["#dff3f1", "#16756b"],
  sand: ["#f2ede2", "#3d3a35"],
} as const;
export type Tint = keyof typeof tint;

/** Soft card shadow (iOS/web) + elevation (Android). */
export const shadow = {
  shadowColor: "#2b2418",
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
