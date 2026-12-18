/**
 * Face ID / fingerprint lock: the owner's phone holds every resident's data.
 * Sits above the whole navigator, so it covers the tabs, /manage, /approve, open sheets and any
 * screen a tapped alert opens. Screens stay mounted underneath, so a half-filled form survives a
 * re-lock. Never locks residents, kitchen staff, the web app, or phones without biometrics.
 */
import * as LocalAuthentication from "expo-local-authentication";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { AppState, BackHandler, Keyboard, Modal, Platform, Text, View } from "react-native";
import { LockSimple } from "phosphor-react-native";
import { FullWindowOverlay } from "react-native-screens";
import { Button } from "@/components/ui";
import { useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";
import { useTheme } from "@/lib/theme-context";

const hasBiometrics = async () => (await LocalAuthentication.hasHardwareAsync()) && (await LocalAuthentication.isEnrolledAsync());

async function authenticate(): Promise<boolean> {
  if (!(await hasBiometrics())) return true; // no biometrics on this phone: the signed-in session is the protection
  return (await LocalAuthentication.authenticateAsync({ promptMessage: "Unlock Smart Group PGs" })).success;
}

/** Locked from the first render of an owner session, and again whenever the app goes to the background. */
function useBiometricLock(active: boolean) {
  const [unlocked, setUnlocked] = useState(false);
  const unlock = useCallback(() => {
    authenticate().then((ok) => { if (ok) setUnlocked(true); }).catch(() => {});
  }, []);
  useEffect(() => {
    if (!active) return;
    let alive = true;
    authenticate().then((ok) => { if (alive && ok) setUnlocked(true); }).catch(() => {});
    const sub = AppState.addEventListener("change", (st) => {
      if (st === "background") { Keyboard.dismiss(); setUnlocked(false); }
      // Nothing to prompt for on a phone without biometrics, so don't make the owner tap Unlock.
      if (st === "active") hasBiometrics().then((has) => { if (alive && !has) setUnlocked(true); }).catch(() => {});
    });
    return () => { alive = false; sub.remove(); setUnlocked(false); };
  }, [active]);
  return { locked: active && !unlocked, unlock };
}

export function OwnerLock({ children }: { children: ReactNode }) {
  const { mode } = useSession();
  useTheme(); // re-render with the new colours when the theme changes
  const { locked, unlock } = useBiometricLock(Platform.OS !== "web" && mode === "owner");
  return (
    <View style={{ flex: 1 }}>
      <View style={{ flex: 1 }} accessibilityElementsHidden={locked} importantForAccessibility={locked ? "no-hide-descendants" : "auto"}>
        {children}
      </View>
      {locked ? <Cover><LockedView onUnlock={unlock} /></Cover> : null}
    </View>
  );
}

/** A plain overlay would sit behind native modals (approve/[id], sheets), so cover the whole window. */
function Cover({ children }: { children: ReactNode }) {
  if (Platform.OS === "ios") return <FullWindowOverlay unstable_accessibilityContainerViewIsModal>{children}</FullWindowOverlay>;
  return (
    <Modal visible animationType="none" statusBarTranslucent navigationBarTranslucent onRequestClose={() => BackHandler.exitApp()}>
      {children}
    </Modal>
  );
}

function LockedView({ onUnlock }: { onUnlock: () => void }) {
  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: space(4), backgroundColor: color.bg, padding: space(8) }}>
      <LockSimple size={48} color={color.ink} weight="light" />
      <Text style={[type.h2, { color: color.ink }]}>Locked</Text>
      <Button title="Unlock" onPress={onUnlock} style={{ alignSelf: "stretch" }} />
    </View>
  );
}
