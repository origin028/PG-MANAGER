import { Stack, usePathname, useRouter } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect } from "react";
import { ActivityIndicator, View } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { ToastHost } from "@/components/motion";
import { WebShell } from "@/components/web-shell";
import { useWide } from "@/lib/layout";
import { onPortalOff } from "@/lib/api";
import { registerOwnerPhone } from "@/lib/push";
import { SessionProvider, useSession } from "@/lib/session";
import { color } from "@/lib/theme";
import { ThemeProvider, useTheme } from "@/lib/theme-context";
import { IS_ADMIN_APP } from "@/lib/variant";

/** Sends people to the right place: signed-out -> welcome, resident -> resident tabs, owner -> owner tabs. */
function Gate() {
  const { ready, mode } = useSession();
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
    if (!ready) return;
    // Paths each mode may visit; anything else redirects to that mode's home. The admin
    // build (owner + kitchen staff) and the public resident build never expose each
    // other's sign-in paths, so neither app can reach the other's login screen at all.
    const allowed: Record<string, string[]> = IS_ADMIN_APP
      ? {
          signedOut: ["/owner-login", "/set-password"],
          resident: [],
          kitchen: ["/kitchen"],
          owner: ["/owner", "/approve", "/manage"],
        }
      : {
          signedOut: ["/welcome", "/resident-login", "/join", "/set-password"],
          resident: ["/resident", "/new-complaint", "/meal-pass", "/complete-kyc", "/access-paused", "/notifications", "/call-management"],
          kitchen: [],
          owner: [],
        };
    const ok = (list: string[]) => list.some((p) => pathname === p || pathname.startsWith(`${p}/`));
    const signedOutHome = IS_ADMIN_APP ? "/owner-login" : "/welcome";
    if (!mode) { if (!ok(allowed.signedOut)) router.replace(signedOutHome); }
    else if (!ok(allowed[mode] ?? [])) router.replace(mode === "resident" ? "/resident" : mode === "kitchen" ? "/kitchen" : mode === "owner" ? "/owner" : signedOutHome);
  }, [ready, mode, pathname, router]);

  if (!ready) {
    return (
      <View style={{ flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: color.bg }}>
        <ActivityIndicator color={color.ink} />
      </View>
    );
  }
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

/** Remounted by `key={mode}` so every screen re-reads the freshly mutated `color.*` tokens. */
function Themed() {
  const { mode } = useTheme();
  return (
    <View key={mode} style={{ flex: 1 }}>
      <StatusBar style={mode === "dark" ? "light" : "dark"} />
      <Gate />
      <ToastHost />
    </View>
  );
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <SessionProvider>
        <ThemeProvider>
          <Themed />
        </ThemeProvider>
      </SessionProvider>
    </SafeAreaProvider>
  );
}
