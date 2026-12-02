/** Light/dark toggle. Residents' preference is the real backend field (`/resident/settings`
 * `dark_mode`, see app/schemas/resident_mobile.py `ResidentPreference`); owners have no such
 * backend concept yet, so their choice is cached locally only, same storage pattern as the
 * session token in lib/api.ts (SecureStore on native, sessionStorage on web). */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";
import { api } from "./api";
import { useSession } from "./session";
import { setThemeMode } from "./theme";

export type ThemeMode = "light" | "dark";
const KEY = "origin_theme_mode";

async function readCached(): Promise<ThemeMode | null> {
  const raw = Platform.OS === "web" ? globalThis.localStorage?.getItem(KEY) : await SecureStore.getItemAsync(KEY);
  return raw === "dark" ? "dark" : raw === "light" ? "light" : null;
}
async function writeCached(mode: ThemeMode) {
  if (Platform.OS === "web") globalThis.localStorage?.setItem(KEY, mode);
  else await SecureStore.setItemAsync(KEY, mode);
}

type Ctx = { mode: ThemeMode; toggle: () => void; setMode: (m: ThemeMode) => void };
const ThemeCtx = createContext<Ctx>({ mode: "light", toggle: () => {}, setMode: () => {} });

export function ThemeProvider({ children }: { children: ReactNode }) {
  const { mode: role } = useSession();
  const [mode, setModeState] = useState<ThemeMode>("light");

  useEffect(() => {
    (async () => {
      const cached = await readCached();
      if (cached) { setModeState(cached); setThemeMode(cached); }
      if (role === "resident") {
        try {
          const s = await api<{ dark_mode: boolean }>("/resident/settings");
          const serverMode: ThemeMode = s.dark_mode ? "dark" : "light";
          setModeState(serverMode); setThemeMode(serverMode); writeCached(serverMode);
        } catch { /* keep cached/local value if settings can't be fetched yet */ }
      }
    })();
  }, [role]);

  const setMode = useCallback((m: ThemeMode) => {
    setModeState(m);
    setThemeMode(m);
    writeCached(m);
    if (role === "resident") api("/resident/settings", { method: "PATCH", json: { dark_mode: m === "dark" } }).catch(() => {});
  }, [role]);
  const toggle = useCallback(() => setMode(mode === "dark" ? "light" : "dark"), [mode, setMode]);

  const value = useMemo(() => ({ mode, toggle, setMode }), [mode, toggle, setMode]);
  return <ThemeCtx.Provider value={value}>{children}</ThemeCtx.Provider>;
}

export const useTheme = () => useContext(ThemeCtx);
