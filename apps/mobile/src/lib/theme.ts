import { setWebTheme } from "./fx";
/**
 * Smart Group PGs design tokens, shared with the website: neutral off-white + near-black ink,
 * with ONE brand accent (the leaf green from the logo) for primary actions and the active state.
 */
const LIGHT = {
  bg: "#f7f8f6",
  card: "#fefefe",
  cream: "#eef0ec",
  ink: "#151a16",
  ink2: "#3c443e",
  ink3: "#616a63",
  line: "#e0e4de",
  /** Edges a person must find to use them (text boxes): 3:1 against the card, unlike the hairline `line`. */
  field: "#858f88",
  accent: "#23684a",
  accentSoft: "#e4efe8",
  onAccent: "#fdfefd",
  ok: "#1b7048",
  okBg: "#e4f2ea",
  warn: "#8a5300",
  warnBg: "#fbf0dc",
  bad: "#b3261e",
  badBg: "#fbe9e7",
};

const DARK: typeof LIGHT = {
  bg: "#101311",
  card: "#181c19",
  cream: "#232824",
  ink: "#edf1ee",
  ink2: "#c6cec8",
  ink3: "#949e97",
  line: "#2c322d",
  field: "#6b756e",
  accent: "#62b98a",
  accentSoft: "#1a3125",
  onAccent: "#07140d",
  ok: "#5cc08c",
  okBg: "#183024",
  warn: "#e0a94f",
  warnBg: "#352a14",
  bad: "#f0776d",
  badBg: "#3a1f1c",
};

/** Mutable in place (not reassigned) so every `color.x` read across the app stays live;
 * `setThemeMode` below mutates these same keys, and the root layout force-remounts the
 * tree on toggle so every component re-reads the fresh values. See lib/theme-context.tsx. */
export const color: typeof LIGHT = { ...LIGHT };

export function setThemeMode(mode: "light" | "dark") {
  Object.assign(color, mode === "dark" ? DARK : LIGHT);
  Object.assign(tint, mode === "dark" ? TINT_DARK : TINT_LIGHT);
  setWebTheme(mode);
}

/** The deep brand-green panel used for the one headline number on a screen. The same in both
 * themes, because the text on it is always light. */
export const brandBlack = "#163829";
export const onBrandBlack = "#fdfefd";

/** [background, foreground] for icon tiles. One accent across the app: decorative tones share the
 * leaf green, and only amber (needs attention) and rose (problem) carry their own colour. */
type TintName = "green" | "amber" | "rose" | "blue" | "violet" | "teal" | "sand";
type TintMap = Record<TintName, readonly [string, string]>;
const tints = (c: typeof LIGHT): TintMap => {
  const leaf = [c.accentSoft, c.accent] as const;
  return { green: leaf, blue: leaf, violet: leaf, teal: leaf, sand: [c.cream, c.ink2], amber: [c.warnBg, c.warn], rose: [c.badBg, c.bad] };
};
const TINT_LIGHT = tints(LIGHT);
const TINT_DARK = tints(DARK);
export const tint: TintMap = { ...TINT_LIGHT };
export type Tint = TintName;

/** Only for things that float above the page (sheets, toasts). Cards use a hairline border. */
export const shadow = {
  shadowColor: "#16241c",
  shadowOpacity: 0.12,
  shadowRadius: 20,
  shadowOffset: { width: 0, height: 6 },
  elevation: 4,
} as const;

/** sm: small controls and badges. md: buttons and inputs. lg: cards and sheets. */
export const radius = { sm: 8, md: 10, lg: 14, pill: 999 } as const;
export const space = (n: number) => n * 4;

/** iOS uses SF Pro automatically (system font); Android uses Roboto. Weights tuned per platform. */
export const type = {
  hero: { fontSize: 36, lineHeight: 40, fontWeight: "700", letterSpacing: -1.2 },
  h1: { fontSize: 26, lineHeight: 32, fontWeight: "700", letterSpacing: -0.6 },
  h2: { fontSize: 18, lineHeight: 24, fontWeight: "600", letterSpacing: -0.3 },
  body: { fontSize: 15, lineHeight: 22, fontWeight: "400" },
  small: { fontSize: 13, lineHeight: 18, fontWeight: "400" },
  label: { fontSize: 14, lineHeight: 20, fontWeight: "600" },
} as const;

/** Whole rupees, or with paise when there are any: a bill of 350.50 must not read as 351. */
export const rupees = (n: number | null | undefined) => {
  const v = Math.round(Number(n ?? 0) * 100) / 100;
  const paise = Number.isInteger(v) ? 0 : 2;
  return `${v < 0 ? "-" : ""}₹${Math.abs(v).toLocaleString("en-IN", { minimumFractionDigits: paise, maximumFractionDigits: paise })}`;
};
