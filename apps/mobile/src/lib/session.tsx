import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, api, setSessionExpiredHandler, tokenStore } from "./api";
import { atMost, clearLocalUserData } from "./cleanup";
import { ownerPushToken } from "./push";

export type Role = "resident" | "owner" | "kitchen";
export type Me = { id: string; full_name: string; email?: string; phone?: string; role: { name: string; display_name?: string } };

type Session = {
  ready: boolean;
  me: Me | null;
  mode: Role | null;
  /** Signed in, but the server couldn't be reached to say who this is. */
  loadError: string | null;
  retry: () => Promise<void>;
  signInWithTokens: (access: string, refresh: string, clientType: string) => Promise<void>;
  signOut: () => Promise<void>;
};

const Ctx = createContext<Session | null>(null);
export const modeOf = (me: Me | null): Role | null =>
  !me ? null : me.role?.name === "RESIDENT" ? "resident" : me.role?.name === "KITCHEN" ? "kitchen" : "owner";

export function SessionProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [me, setMe] = useState<Me | null>(null);

  const [loadError, setLoadError] = useState<string | null>(null);

  const loadMe = useCallback(async () => {
    try {
      setMe(await api<Me>("/auth/me"));
    } catch (e) {
      // Only 401/403 mean signed out. No signal, a struggling server or anything else unexpected
      // keeps the tokens and shows Retry (the Gate's loadError screen).
      const s = e instanceof ApiError ? e.status : 0;
      if (s !== 401 && s !== 403) throw e;
      await tokenStore.clear();
      await clearLocalUserData();
      setMe(null);
    }
  }, []);

  const retry = useCallback(async () => {
    try {
      if (await tokenStore.get()) await loadMe();
      setLoadError(null);
    } catch (e) {
      setLoadError((e as Error).message);
    }
  }, [loadMe]);

  useEffect(() => {
    setSessionExpiredHandler(() => { clearLocalUserData().finally(() => { setLoadError(null); setMe(null); }); });
    (async () => {
      await retry();
      setReady(true);
    })();
  }, [retry]);

  const value = useMemo<Session>(
    () => ({
      ready,
      me,
      mode: modeOf(me),
      loadError,
      retry,
      async signInWithTokens(access, refresh, clientType) {
        await tokenStore.set({ access, refresh, clientType });
        await loadMe();
      },
      async signOut() {
        const t = await tokenStore.get();
        // While the session still works: revoke it, and tell the server to stop alerting this phone.
        // Older servers ignore device_token.
        if (t) await atMost(5000, api("/auth/logout", { method: "POST", json: { refresh_token: t.refresh, device_token: ownerPushToken() ?? undefined } }));
        await tokenStore.clear();
        await clearLocalUserData();
        setLoadError(null);
        setMe(null);
      },
    }),
    [ready, me, loadError, retry, loadMe],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession() {
  const s = useContext(Ctx);
  if (!s) throw new Error("useSession must be used inside SessionProvider");
  return s;
}
