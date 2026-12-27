import { useState } from "react";
import { Alert, Platform, Text, View } from "react-native";
import { router } from "expo-router";
import { CaretRight, DoorOpen, HandCoins, Moon, Phone, ShieldCheck, Sun, Trash } from "phosphor-react-native";
import { AccountSecurity } from "@/components/account-security";
import { Avatar, confirmAction } from "@/components/kit";
import { Body, Button, Card, ErrorBox, H2, LoadingCards, Row, Screen } from "@/components/ui";
import { fmtDate } from "@/lib/dates";
import { api } from "@/lib/api";
import { PRIVACY_URL, openLegal } from "@/lib/legal";
import { useProtectedImage } from "@/lib/owner";
import { useSession } from "@/lib/session";
import { useTheme } from "@/lib/theme-context";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Profile = {
  full_name: string; phone: string; email: string; avatar_url?: string | null; status: string; occupation?: string;
  emergency_contact_name?: string; emergency_contact_phone?: string;
  stay_details: { property_name: string; property_address?: string; room_number?: string; bed_number?: string; check_in_date?: string; monthly_rent: number };
};
type Deposit = { deposit_held: number; refund_percent: number; refund_on_exit: number };

export default function Me() {
  const { signOut } = useSession();
  const { mode, toggle } = useTheme();
  const p = useData<Profile>("/resident/profile");
  const dep = useData<Deposit>("/resident/deposit");
  const [exitBusy, setExitBusy] = useState(false);
  const [exitError, setExitError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [deletion, setDeletion] = useState<{ busy: boolean; sent: boolean; error: string | null }>({ busy: false, sent: false, error: null });

  const confirmOut = () => {
    if (Platform.OS === "web") return signOut();
    Alert.alert("Sign out?", undefined, [{ text: "Cancel", style: "cancel" }, { text: "Sign out", style: "destructive", onPress: signOut }]);
  };

  async function initiateExit() {
    setExitBusy(true); setExitError(null);
    try {
      const r = await api<{ status: string }>("/resident/exit-request", { method: "POST" });
      setStatus(r.status);
    } catch (e) { setExitError((e as Error).message); } finally { setExitBusy(false); }
  }
  async function requestDeletion() {
    setDeletion({ busy: true, sent: false, error: null });
    try {
      await api("/resident/deletion-request", { method: "POST", json: {} });
      setDeletion({ busy: false, sent: true, error: null });
    } catch (e) { setDeletion({ busy: false, sent: false, error: (e as Error).message }); }
  }
  const residentStatus = status ?? p.data?.status;
  const avatarUri = useProtectedImage(p.data?.avatar_url ?? "/resident/selfie");

  return (
    <Screen onRefresh={() => { p.reload(); dep.reload(); }} refreshing={p.refreshing}>
      {p.loading ? <LoadingCards n={2} /> : p.error && !p.data ? <View style={{ marginTop: space(4) }}><ErrorBox message={p.error} onRetry={p.reload} /></View> : p.data && (
        <>
          <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), marginTop: space(3), marginBottom: space(5) }}>
            <Avatar name={p.data.full_name} photoUrl={avatarUri} size={56} />
            <Text style={[type.h1, { color: color.ink, flex: 1 }]} numberOfLines={1}>{p.data.full_name}</Text>
          </View>

          <Card style={{ paddingVertical: space(2) }}>
            <Row label="Home" value={p.data.stay_details.property_name} />
            <Row label="Room / bed" value={`${p.data.stay_details.room_number ?? "-"} / ${p.data.stay_details.bed_number ?? "-"}`} />
            <Row label="Monthly rent" value={rupees(p.data.stay_details.monthly_rent)} />
            <Row label="Living here since" value={fmtDate(p.data.stay_details.check_in_date)} />
          </Card>

          {dep.data ? (
            <Card tone="cream" style={{ marginTop: space(3), gap: space(2) }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                <HandCoins size={22} color={color.ink} />
                <Text style={[type.label, { color: color.ink }]}>Security deposit</Text>
              </View>
              <Text style={{ fontSize: 30, fontWeight: "700", letterSpacing: -1, color: color.ink }}>{rupees(dep.data.deposit_held)}</Text>
              <Body>You get {rupees(dep.data.refund_on_exit)} back when you move out ({dep.data.refund_percent}%), however long you stay.</Body>
            </Card>
          ) : null}

          <H2>Contact</H2>
          <Card style={{ paddingVertical: space(2) }}>
            <Row label="Mobile" value={p.data.phone} />
            <Row label="Email" value={p.data.email} />
            {p.data.emergency_contact_name ? <Row label="Emergency" value={`${p.data.emergency_contact_name}${p.data.emergency_contact_phone ? `, ${p.data.emergency_contact_phone}` : ""}`} /> : null}
          </Card>

          <Card onPress={() => router.push("/call-management")} style={{ marginTop: space(3), flexDirection: "row", alignItems: "center", gap: space(3) }}>
            <Phone size={20} color={color.ink} />
            <Text style={[type.label, { color: color.ink, flex: 1 }]}>Call management</Text>
            <CaretRight size={18} color={color.ink3} />
          </Card>

          <H2>Appearance</H2>
          <Card onPress={toggle} style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
            {mode === "dark" ? <Moon size={20} color={color.ink} /> : <Sun size={20} color={color.ink} />}
            <Text style={[type.label, { color: color.ink, flex: 1 }]}>{mode === "dark" ? "Dark" : "Light"}</Text>
            <Text style={[type.label, { color: color.accent }]}>Switch to {mode === "dark" ? "light" : "dark"}</Text>
          </Card>

          {residentStatus !== "NOTICE_PERIOD" && residentStatus !== "CHECKED_OUT" ? (
            <Card style={{ marginTop: space(8), gap: space(2) }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                <DoorOpen size={20} color={color.ink} />
                <Text style={[type.label, { color: color.ink }]}>Moving out?</Text>
              </View>
              <Body muted>Let your PG know you're planning to move out.</Body>
              {exitError ? <ErrorBox message={exitError} /> : null}
              <Button title="Initiate exit" variant="secondary" loading={exitBusy}
                onPress={() => confirmAction("Initiate exit?", "Your PG will be notified and will follow up about your move-out date and deposit.", "Initiate exit", initiateExit, false)} />
            </Card>
          ) : residentStatus === "NOTICE_PERIOD" ? (
            <Card tone="cream" style={{ marginTop: space(8) }}>
              <Body>Exit requested. Your PG will reach out about your move-out.</Body>
            </Card>
          ) : null}

          <H2>Privacy</H2>
          {PRIVACY_URL ? (
            <Card onPress={() => openLegal(PRIVACY_URL)} style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
              <ShieldCheck size={20} color={color.ink} />
              <Text style={[type.label, { color: color.ink, flex: 1 }]}>Privacy Policy and Terms</Text>
              <CaretRight size={18} color={color.ink3} />
            </Card>
          ) : null}
          <Card style={{ marginTop: space(3), gap: space(2) }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
              <Trash size={20} color={color.ink} />
              <Text style={[type.label, { color: color.ink }]}>Delete my account</Text>
            </View>
            {deletion.sent ? (
              <Body>Request sent. Your PG will contact you before anything is deleted. Payment records they must keep by law stay.</Body>
            ) : (
              <>
                <Body muted>Ask your PG to delete your account and personal data. Rent and payment records may have to be kept.</Body>
                {deletion.error ? <ErrorBox message={deletion.error} /> : null}
                <Button title="Request deletion" variant="secondary" loading={deletion.busy}
                  onPress={() => confirmAction("Ask to delete your account?", "Your PG will be told and will contact you. Nothing is deleted until they do.", "Send request", requestDeletion)} />
              </>
            )}
          </Card>
        </>
      )}
      {p.data ? <AccountSecurity /> : null}
      <Button title="Sign out" variant="danger" onPress={confirmOut} style={{ marginTop: space(4) }} />
      <Body muted style={{ textAlign: "center", marginTop: space(4) }}>Smart Group PGs</Body>
      <Text style={[type.small, { color: color.ink3, textAlign: "center", marginTop: space(1) }]}>Developed by Origin</Text>
    </Screen>
  );
}
