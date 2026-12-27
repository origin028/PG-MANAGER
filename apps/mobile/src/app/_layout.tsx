import "@/lib/password-link"; // first: takes the token out of the address bar
import { Stack, usePathname, useRouter, type ErrorBoundaryProps } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { ActivityIndicator, Platform, Text, View } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { ToastHost } from "@/components/motion";
import { OwnerLock } from "@/components/owner-lock";
import { Button, ErrorBox } from "@/components/ui";
import { WebShell } from "@/components/web-shell";
import { useWide } from "@/lib/layout";
import { onPortalOff } from "@/lib/api";
import { registerOwnerPhone } from "@/lib/push";
import { SessionProvider, useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";
import { ThemeProvider, useTheme } from "@/lib/theme-context";
import { LanguageProvider } from "@/lib/i18n";
import { IS_ADMIN_APP } from "@/lib/variant";
import { installWebFx } from "@/lib/fx";

installWebFx();

/** Sends people to the right place: signed-out -> welcome, resident -> resident tabs, owner -> owner tabs. */
function Gate() {
  const { ready, mode, loadError, retry, signOut } = useSession();
  const [retrying, setRetrying] = useState(false);
  const wide = useWide();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (mode === "owner") registerOwnerPhone();
  }, [mode]);

  useEffect(() => {
    onPortalOff.current = mode === "resident" ? () => { if (!pathname.startsWith("/access-paused") && !pathname.startsWith("/complete-kyc")) router.replace("/access-paused"); } : null;
  }, [mode, pathname, router]);

  useEffect(() => {
    if (!ready || loadError) return;
    // The link in a "create your password" email works on either build, whoever is signed in there.
    if (pathname === "/create-password") return;
    // Paths each mode may visit; anything else redirects to that mode's home. Only the
    // SIGNED-OUT entry points differ by build -- the admin build never exposes the resident
    // welcome/login screens and vice versa, so a brand-new visitor can never even find the
    // other app's login. An already-authenticated owner/kitchen session keeps full access on
    // either build: that's just today's shared URL (origin-living-app.vercel.app) still being
    // used for owner logins until the separate admin app fully replaces it, and the backend
    // enforces the real role check on every request regardless of which build this is.
    const allowed: Record<string, string[]> = {
      signedOut: IS_ADMIN_APP ? ["/owner-login", "/set-password"] : ["/welcome", "/resident-login", "/join", "/set-password"],
      resident: IS_ADMIN_APP ? [] : ["/resident", "/new-complaint", "/meal-pass", "/complete-kyc", "/access-paused", "/notifications", "/call-management"],
      kitchen: ["/kitchen"],
      owner: ["/owner", "/approve", "/manage"],
    };
    const ok = (list: string[]) => list.some((p) => pathname === p || pathname.startsWith(`${p}/`));
    const signedOutHome = IS_ADMIN_APP ? "/owner-login" : "/welcome";
    if (!mode) {
      if (ok(allowed.signedOut)) return;
      // Close every open screen: left in the stack, they would show the next person this one's data.
      if (router.canDismiss()) router.dismissAll();
      router.replace(signedOutHome);
    }
    else if (!ok(allowed[mode] ?? [])) router.replace(mode === "resident" ? "/resident" : mode === "kitchen" ? "/kitchen" : mode === "owner" ? "/owner" : signedOutHome);
  }, [ready, loadError, mode, pathname, router]);

  if (loadError) {
    return (
      <View style={{ flex: 1, justifyContent: "center", alignSelf: "center", width: "100%", maxWidth: 420, padding: space(6), gap: space(3) }}>
        <ErrorBox message={loadError} />
        <Button title="Try again" loading={retrying} onPress={() => { setRetrying(true); retry().finally(() => setRetrying(false)); }} />
        <Button title={IS_ADMIN_APP || mode === "owner" || mode === "kitchen" ? "Logout" : "Sign out"} variant="ghost" onPress={signOut} />
      </View>
    );
  }
  if (!ready) return <Starting />;
  const stack = (
    <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: color.bg }, animation: "fade" }}>
      <Stack.Screen name="new-complaint" options={{ presentation: "modal", animation: "slide_from_bottom" }} />
      <Stack.Screen name="approve/[id]" options={{ presentation: "modal", animation: "slide_from_bottom" }} />
      <Stack.Screen name="meal-pass" options={{ presentation: "modal", animation: "slide_from_bottom" }} />

    </Stack>
  );
  // Desktop browsers get a sidebar dashboard; phones keep the app layout.
  return wide && mode ? <WebShell mode={mode}>{stack}</WebShell> : stack;
}

/** First load. The server sleeps when nobody has used it for a while and can take up to a minute
 * to wake, so after a few seconds say so instead of showing a spinner that looks stuck. */
function Starting() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), 4000);
    return () => clearTimeout(t);
  }, []);
  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: space(3), padding: space(6), backgroundColor: color.bg }}>
      <ActivityIndicator color={color.ink} />
      {slow ? (
        <Text accessibilityLiveRegion="polite" style={[type.body, { color: color.ink3, textAlign: "center", maxWidth: 320 }]}>
          Waking up the server. This can take up to a minute the first time.
        </Text>
      ) : null}
    </View>
  );
}

/** Remounted by `key={mode}` so every screen re-reads the freshly mutated `color.*` tokens. */
function Themed() {
  const { mode } = useTheme();
  return (
    <View key={mode} style={{ flex: 1, backgroundColor: color.bg }}>
      <StatusBar style={mode === "dark" ? "light" : "dark"} />
      <Gate />
      <ToastHost />
    </View>
  );
}

/** Shown instead of a blank page when a screen crashes. On the web that is mostly a screen whose file
 * could not be downloaded (no internet, or the site was updated meanwhile); only a reload fetches it again. */
export function ErrorBoundary({ error, retry }: ErrorBoundaryProps) {
  const notLoaded = Platform.OS === "web" && /load|fetch|import/i.test(error.message);
  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", padding: space(6), gap: space(4), backgroundColor: color.bg }}>
      <Text style={[type.h2, { color: color.ink, textAlign: "center" }]} accessibilityRole="header">{notLoaded ? "This page didn't load" : "Something went wrong"}</Text>
      <Text style={[type.body, { color: color.ink3, textAlign: "center", maxWidth: 320 }]}>{notLoaded ? "Check your internet connection, then try again." : "Please try again. If it keeps happening, close the app and open it again."}</Text>
      <Button title="Try again" onPress={() => { if (Platform.OS === "web") window.location.reload(); else retry(); }} />
    </View>
  );
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <SessionProvider>
        <LanguageProvider>
        <ThemeProvider>
          {/* Above Themed, which remounts on a theme change: that must not re-lock the app. */}
          <OwnerLock>
            <Themed />
          </OwnerLock>
        </ThemeProvider>
        </LanguageProvider>
      </SessionProvider>
    </SafeAreaProvider>
  );
}
