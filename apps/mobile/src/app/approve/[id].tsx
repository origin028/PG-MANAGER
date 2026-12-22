import { router, useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { X } from "phosphor-react-native";
import { BedPicker, type FreeBed } from "@/components/bed-picker";
import { Avatar, goBack } from "@/components/kit";
import { toast } from "@/components/motion";
import { Body, Button, Card, Empty, ErrorBox, Field, H2, Row, Screen, Segmented } from "@/components/ui";
import type { Pending } from "@/app/manage/approvals";
import { KycDoc } from "@/components/kyc-doc";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/dates";
import { depositRefund, loadProtectedImage } from "@/lib/owner";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

const DOCS = [
  ["aadhaar_front", "Aadhaar front"], ["aadhaar_back", "Aadhaar back"], ["pan_card", "PAN"], ["passport", "Passport"],
] as const;

const addressOf = (p: Pending) => [p.house_flat_no, p.street, p.landmark, p.city, p.state, p.pincode].filter(Boolean).join(", ");

/** The sign-up travels in the link from Approvals; a cut-off link must not crash the screen. */
const parse = (data?: string): Pending | null => { try { return data ? JSON.parse(data) : null; } catch { return null; } };
const close = () => goBack("/manage/approvals");

export default function Approve() {
  const { id, data } = useLocalSearchParams<{ id: string; data?: string }>();
  const p = parse(data);
  const [selfie, setSelfie] = useState<string | null>(null);
  const [bed, setBed] = useState<FreeBed | null>(null);
  const [rent, setRent] = useState("");
  const [deposit, setDeposit] = useState("");
  const company = useData<{ deposit_refund_percent?: number }>("/settings/company");
  const back = Number(deposit) > 0 ? depositRefund(Number(deposit), company.data?.deposit_refund_percent) : null;
  const [dueDay, setDueDay] = useState("5");
  const [reason, setReason] = useState("");
  const [mode, setMode] = useState<"approve" | "reject">("approve");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState(0);
  const onMissing = useCallback(() => setMissing((m) => m + 1), []);

  useEffect(() => {
    if (!id) return;
    loadProtectedImage(`/residents/${id}/kyc-document/resident_selfie`).then(setSelfie).catch(() => setSelfie(null));
  }, [id]);

  const validDay = Number(dueDay) >= 1 && Number(dueDay) <= 28;
  const chooseBed = (b: FreeBed) => {
    setBed(b);
    if (b.monthly_rent) setRent(String(b.monthly_rent));
  };

  async function approve() {
    if (!bed) return;
    setBusy(true); setError(null);
    try {
      await api(`/residents/${id}/approve`, { method: "POST", json: { room_id: bed.room_id, bed_id: bed.id, monthly_rent: Number(rent), rent_due_day: Number(dueDay) } });
      if (Number(deposit) > 0) {
        try {
          await api(`/residents/${id}/deposit`, { method: "POST", json: { amount: Number(deposit).toFixed(2), note: "Deposit received at joining" } });
        } catch {
          // They are approved already, so approving again would fail: finish the deposit on their own page.
          toast("Approved, but the deposit wasn't saved. Record it here.", "error");
          router.replace({ pathname: "/manage/resident/[id]", params: { id } });
          return;
        }
      }
      close();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function reject() {
    setBusy(true); setError(null);
    try {
      await api(`/residents/${id}/reject`, { method: "POST", json: { reason: reason.trim() } });
      close();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  if (!p) return (
    <Screen>
      <View style={{ height: space(8) }} />
      <Empty title="Open this from Approvals" body="Pick the person again from the list of new sign-ups." action={<Button title="Go to Approvals" onPress={() => router.replace("/manage/approvals")} />} />
    </Screen>
  );

  return (
    <Screen>
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginTop: space(4), gap: space(3) }}>
        <Avatar name={p.full_name} photoUrl={selfie} size={44} />
        <Text style={[type.h1, { color: color.ink, flex: 1 }]} numberOfLines={1}>{p.full_name}</Text>
        <Pressable onPress={close} hitSlop={12} accessibilityLabel="Close"><X size={26} color={color.ink} /></Pressable>
      </View>
      <Card style={{ paddingVertical: space(2), marginTop: space(4) }}>
        <Row label="Mobile" value={p.phone} />
        <Row label="Email" value={p.email} />
        {p.occupation ? <Row label="Occupation" value={p.occupation} /> : null}
        {p.date_of_birth ? <Row label="Born" value={fmtDate(p.date_of_birth)} /> : null}
        {p.emergency_contact ? <Row label="Emergency" value={p.emergency_contact} /> : null}
        {addressOf(p) ? <Row label="Permanent address" value={addressOf(p)} /> : null}
        <Row label="Home" value={p.property_name} />
      </Card>

      <H2>Documents</H2>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: space(3) }}>
        {DOCS.map(([doc, label]) => <KycDoc key={doc} residentId={id} doc={doc} label={label} onMissing={onMissing} />)}
      </ScrollView>
      {missing === DOCS.length ? <Body muted>No documents uploaded. Ask the resident to sign up again from the app.</Body> : null}

      <View style={{ marginTop: space(7) }}>
        <Segmented value={mode} onChange={setMode} options={[{ value: "approve", label: "Approve" }, { value: "reject", label: "Reject" }]} />
      </View>

      {mode === "approve" ? (
        <>
          <H2>Assign a bed</H2>
          <BedPicker propertyId={p.property_id} value={bed?.id ?? ""} onChange={chooseBed} />
          <View style={{ height: space(4) }} />
          <Field label="Monthly rent (₹)" value={rent} onChangeText={(t) => setRent(t.replace(/\D/g, ""))} keyboardType="number-pad" />
          <Field label="Rent due every month on (day)" value={dueDay} onChangeText={(t) => setDueDay(t.replace(/\D/g, "").slice(0, 2))} keyboardType="number-pad"
            hint={validDay ? `Rent is due on day ${dueDay} of every month.` : "Enter a day from 1 to 28."} />
          <Field label="Deposit received (₹)" value={deposit} onChangeText={(t) => setDeposit(t.replace(/\D/g, ""))} keyboardType="number-pad" hint={back != null ? `They get ${rupees(back)} back when they leave (${company.data?.deposit_refund_percent}%).` : Number(deposit) > 0 ? undefined : "Leave empty if not collected yet."} />
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Approve and assign bed" onPress={approve} loading={busy} disabled={!bed || Number(rent) <= 0 || !validDay} style={{ marginTop: space(2) }} />
        </>
      ) : (
        <>
          <View style={{ height: space(4) }} />
          <Field label="Reason (sent to the applicant)" value={reason} onChangeText={setReason} multiline placeholder="e.g. Aadhaar photo is not readable" />
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Reject application" variant="danger" onPress={reject} loading={busy} disabled={reason.trim().length < 5} />
        </>
      )}
    </Screen>
  );
}
