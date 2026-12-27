/** Resident-side languages: English, Kannada, Hindi. No library: a flat dictionary per language
 * (lib/i18n/en.ts is the source of keys; kn.ts and hi.ts must have exactly the same keys, which
 * TypeScript checks through the `Dict` type), `{name}` placeholders, and English as the fallback.
 * The choice is kept on the device, same storage as the theme choice in lib/theme-context.tsx
 * (SecureStore on native, localStorage on web). Owner, admin and kitchen screens stay English. */
import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";
import { en, type Dict, type Key } from "./i18n/en";
import { hi } from "./i18n/hi";
import { kn } from "./i18n/kn";

export type { Key };
export type Lang = "en" | "kn" | "hi";
export const LANGS: { value: Lang; label: string }[] = [
  { value: "en", label: "English" },
  { value: "kn", label: "ಕನ್ನಡ" },
  { value: "hi", label: "हिन्दी" },
];
const DICTS: Record<Lang, Dict> = { en, kn, hi };
const KEY = "origin_language";

let current: Lang = "en";

type Vars = Record<string, string | number>;
const fill = (s: string, vars?: Vars) => (vars ? s.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m)) : s);

function lookup(lang: Lang, key: string): string | undefined {
  return (DICTS[lang] as Record<string, string>)[key] ?? (en as Record<string, string>)[key];
}

/** Text for `key` in the current language, falling back to English. */
export function t(key: Key, vars?: Vars): string {
  return fill(lookup(current, key) ?? key, vars);
}
/** Always English: for screens that stay English (owner/staff) but share a component with residents. */
export function tEn(key: Key, vars?: Vars): string {
  return fill(lookup("en", key) ?? key, vars);
}
/** For keys built from server values (statuses, categories): `fallback` when no dictionary has it. */
export function tOr(key: string, fallback: string, vars?: Vars): string {
  return fill(lookup(current, key) ?? fallback, vars);
}

async function readSaved(): Promise<Lang | null> {
  try {
    const raw = Platform.OS === "web" ? globalThis.localStorage?.getItem(KEY) : await SecureStore.getItemAsync(KEY);
    return raw === "kn" || raw === "hi" || raw === "en" ? raw : null;
  } catch { return null; }
}
async function save(lang: Lang) {
  try {
    if (Platform.OS === "web") globalThis.localStorage?.setItem(KEY, lang);
    else await SecureStore.setItemAsync(KEY, lang);
  } catch { /* the choice still applies for this session */ }
}

type Ctx = { lang: Lang; setLang: (l: Lang) => void; t: typeof t; tOr: typeof tOr };
const LangCtx = createContext<Ctx>({ lang: "en", setLang: () => {}, t, tOr });

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>("en");

  useEffect(() => {
    readSaved().then((l) => { if (l) { current = l; setLangState(l); } });
  }, []);

  const setLang = useCallback((l: Lang) => {
    current = l;
    setLangState(l);
    save(l);
  }, []);

  // Bound to this render's language. `current` (for the plain `t`) is set in setLang, before the re-render.
  const value = useMemo<Ctx>(() => ({
    lang,
    setLang,
    t: (k, v) => fill(lookup(lang, k) ?? k, v),
    tOr: (k, f, v) => fill(lookup(lang, k) ?? f, v),
  }), [lang, setLang]);
  return createElement(LangCtx.Provider, { value }, children);
}

/** Current language and `t`; any component using it re-renders when the language changes. */
export const useI18n = () => useContext(LangCtx);
