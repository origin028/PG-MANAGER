import { router, useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { X } from "phosphor-react-native";
import { BedPicker, type FreeBed } from "@/components/bed-picker";
import { DatePickerField } from "@/components/date-picker-field";
import { Avatar, goBack, wholeRupees } from "@/components/kit";
import { toast } from "@/components/motion";
import { Body, Button, Card, Empty, ErrorBox, Field, H2, LoadingCards, Row, Screen, Segmented } from "@/components/ui";
import type { Pending } from "@/app/manage/approvals";
import { KycDoc } from "@/components/kyc-doc";
import { api } from "@/lib/api";
import { fmtDate, localToday } from "@/lib/dates";
import { depositRefund, loadProtectedImage } from "@/lib/owner";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

const DOCS = [
  ["aadhaar_front", "Aadhaar front"], ["aadhaar_back", "Aadhaar back"], ["pan_card", "PAN"], ["passport", "Passport"],
] as const;

const addressOf = (p: Pending) => [p.house_flat_no, p.street, p.landmark, p.city, p.state, p.pincode].filter(Boolean).join(", ");

const close = () => goBack("/manage/approvals");

export default function Approve() {
  // Loaded by id: the applicant's phone, birth date and contacts never sit in the page address.
  const { id } = useLocalSearchParams<{ id: string }>();
  const one = useData<Pending>(id ? `/residents/pending-approvals/${id}` : null);
  const p = one.data ?? null;
  const [selfie, setSelfie] = useState<string | null>(null);
  const [bed, setBed] = useState<FreeBed | null>(null);
  const [rent, setRent] = useState("");
  const [deposit, setDeposit] = useState("");
  const company = useData<{ deposit_refund_percent?: number }>("/settings/company");
  const back = Number(deposit) > 0 ? depositRefund(Number(deposit), company.data?.deposit_refund_percent) : null;
  const [dueDay, setDueDay] = useState("5");
  const [moveIn, setMoveIn] = useState(localToday());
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
      // The deposit goes with the approval, so it is held from day one (move-out refunds it).
      await api(`/residents/${id}/approve`, { method: "POST", json: {
        room_id: bed.room_id, bed_id: bed.id, monthly_rent: Number(rent), rent_due_day: Number(dueDay),
        security_deposit: Number(deposit) > 0 ? Number(deposit) : undefined, check_in_date: moveIn || undefined,
      } });
      toast(Number(deposit) > 0 ? `Approved. Deposit of ${rupees(Number(deposit))} recorded.` : "Approved.");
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
      {one.loading ? <LoadingCards n={2} /> : one.error && !one.isEmptyError && !/already approved|not found/i.test(one.error)
        ? <ErrorBox message={one.error} onRetry={one.reload} />
        : <Empty title="This sign-up isn't waiting any more" body="It may have been approved or rejected already. Pick someone from the list of new sign-ups." action={<Button title="Go to Approvals" onPress={() => router.replace("/manage/approvals")} />} />}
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
          <Field label="Monthly rent (₹)" value={rent} onChangeText={(t) => setRent(wholeRupees(t))} keyboardType="number-pad" />
          <Field label="Rent due every month on (day)" value={dueDay} onChangeText={(t) => setDueDay(t.replace(/\D/g, "").slice(0, 2))} keyboardType="number-pad"
            hint={validDay ? `Rent is due on day ${dueDay} of every month.` : "Enter a day from 1 to 28."} />
          <DatePickerField label="Moves in on" value={moveIn} onChange={setMoveIn} hint="Rent starts from this day. The first bill is due on the due day after it." />
          <Field label="Deposit received (₹)" value={deposit} onChangeText={(t) => setDeposit(wholeRupees(t))} keyboardType="number-pad"
            error={Number(rent) > 0 && Number(deposit) > Number(rent) * 6 ? `That is more than 6 months' rent (${rupees(Number(deposit))}). Check the amount.` : null}
            hint={back != null ? `They get ${rupees(back)} back when they leave (${company.data?.deposit_refund_percent}%).` : Number(deposit) > 0 ? undefined : "Leave empty if not collected yet."} />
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
