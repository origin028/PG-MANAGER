/** The "I agree" box shown before ID photos are sent. Starts unticked; the screen keeps the send
 * button disabled until it is ticked, and sends POLICY_VERSION with the photos. */
import { Pressable, Text, View } from "react-native";
import { Check } from "@/components/icons";
import { tap } from "@/components/ui";
import { PRIVACY_URL, TERMS_URL, openLegal } from "@/lib/legal";
import { color, radius, space, type } from "@/lib/theme";

export function ConsentBox({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <View style={{ flexDirection: "row", gap: space(3), alignItems: "flex-start", marginTop: space(5) }}>
      <Pressable
        onPress={() => { tap(); onChange(!checked); }}
        accessibilityRole="checkbox"
        accessibilityState={{ checked }}
        aria-checked={checked}
        accessibilityLabel="I agree to my ID being stored for verification"
        hitSlop={10}
        style={{ width: 24, height: 24, borderRadius: radius.sm, borderWidth: 1.5, alignItems: "center", justifyContent: "center",
          borderColor: checked ? color.accent : color.ink3, backgroundColor: checked ? color.accent : "transparent", marginTop: 2 }}
      >
        {checked ? <Check size={16} color="#fff" weight="bold" /> : null}
      </Pressable>
      <Text style={[type.body, { color: color.ink2, flex: 1 }]}>
        I agree that my PG may store these ID photos and details to verify who I am, as the
        {PRIVACY_URL ? <Text style={{ color: color.accent }} onPress={() => openLegal(PRIVACY_URL)} accessibilityRole="link"> Privacy Policy</Text> : " Privacy Policy"} explains.
        {TERMS_URL ? <> See also the <Text style={{ color: color.accent }} onPress={() => openLegal(TERMS_URL)} accessibilityRole="link">Terms</Text>.</> : null}
      </Text>
    </View>
  );
}

/** Small "Privacy · Terms" links for signed-out screens. Nothing when the website address isn't set. */
/** The page footer: Privacy Policy · Terms, then "Developed by Origin", centred as one block. */
export function AppFooter({ style }: { style?: object }) {
  return (
    <View style={[{ alignItems: "center", gap: space(2), width: "100%" }, style]}>
      <LegalLinks />
      <Text style={[type.small, { color: color.ink3, textAlign: "center" }]}>Developed by Origin</Text>
    </View>
  );
}

export function LegalLinks() {
  if (!PRIVACY_URL) return null;
  const link = (label: string, url: string) => (
    <Text style={[type.label, { color: color.ink3, fontSize: 13 }]} onPress={() => openLegal(url)} accessibilityRole="link">{label}</Text>
  );
  return (
    <View style={{ flexDirection: "row", justifyContent: "center", gap: space(4) }}>
      {link("Privacy Policy", PRIVACY_URL)}
      {link("Terms", TERMS_URL)}
    </View>
  );
}
