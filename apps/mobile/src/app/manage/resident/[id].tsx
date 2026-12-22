import { useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ScrollView, Switch, Text, View } from "react-native";
import { BedPicker, type FreeBed } from "@/components/bed-picker";
import { Divider, Header, confirmAction, digits, goBack, money, nice } from "@/components/kit";
import { Badge, Body, Button, Card, ErrorBox, Field, H2, LoadingCards, Row, Screen, Segmented, statusTone } from "@/components/ui";
import { KycDoc } from "@/components/kyc-doc";
import { newFormKey } from "@/lib/form-key";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/dates";
import { useProperties } from "@/lib/owner";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Detail = {
  id: string;
  full_name: string;
  phone: string;
  email?: string;
  property_id: string;
  property_name?: string;
  room_id?: string;
  room_number?: string;
  bed_id?: string;
  bed_number?: string;
  check_in_date?: string;
  expected_check_out_date?: string | null;
  actual_check_out_date?: string | null;
  monthly_rent: number;
  security_deposit?: number;
  status: string;
  kyc_status?: string;
  id_proof_type?: string;
  id_proof_number_masked?: string;
  date_of_birth?: string;
  gender?: string;
  occupation?: string;
  emergency_contact_name?: string;
  emergency_contact_phone?: string;
  permanent_address?: string;
  pincode?: string;
  address?: string;
  verified_at?: string;
  created_at?: string;
  updated_at?: string;
  portal_enabled: boolean;
  portal_reason?: string | null;
  kyc_days_left?: number | null;
  kyc_submitted?: boolean;
  /** ID photos actually on file; older servers omit it and we probe every type instead. */
  kyc_documents?: string[] | null;
};

type Deposit = {
  deposit_held: string;
  refund_if_moving_out_today: string;
  retained_by_policy: string;
  entries: { type: string; amount: string; note?: string; at: string }[];
};

type Panel = null | "edit" | "move" | "deposit" | "checkout" | "reject" | "password";

const DOCS = [
  ["aadhaar_front", "Aadhaar front"],
  ["aadhaar_back", "Aadhaar back"],
  ["pan_card", "PAN"],
  ["passport", "Passport"],
  ["resident_selfie", "Selfie"],
] as const;

export default function ResidentDetail() {
  const { id, invite } = useLocalSearchParams<{ id: string; invite?: string }>();
  const r = useData<Detail>(`/residents/${id}`);
  const dep = useData<Deposit>(`/residents/${id}/deposit`);
  // Owners with more than one PG: point the shared PG selection at this resident's PG, so going
  // back to Residents/Rooms lists them instead of an unrelated PG showing "No residents yet".
  const { setCurrent } = useProperties();
  const residentPg = r.data?.property_id;
  useEffect(() => { if (residentPg) setCurrent(residentPg); }, [residentPg, setCurrent]);
  const [panel, setPanel] = useState<Panel>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(
    invite === "sent"
      ? "Resident added. We emailed them a code to set their password; they'll fill in their details and KYC themselves."
      : invite === "failed" || invite === "none"
      ? "Resident added. Set a password for them below so they can sign in now."
      : null,
  );
  const [newPassword, setNewPassword] = useState("");
  const [form, setForm] = useState({
    full_name: "",
    phone: "",
    email: "",
    monthly_rent: "",
    security_deposit: "",
  });
  const [bed, setBed] = useState<FreeBed | null>(null);
  const [amount, setAmount] = useState("");
  const [depositKey, setDepositKey] = useState("");
  const [damage, setDamage] = useState("");
  const [reason, setReason] = useState("");
  const [missingDocs, setMissingDocs] = useState(0);
  const onMissing = useCallback(() => setMissingDocs((m) => m + 1), []);
  const refresh = () => {
    r.reload();
    dep.reload();
  };

  const open = (p: Panel) => {
    setError(null);
    setNotice(null);
    if (p === "edit" && r.data) {
      const d = r.data;
      setForm({
        full_name: d.full_name || "",
        phone: d.phone || "",
        email: d.email ?? "",
        monthly_rent: String(d.monthly_rent ?? ""),
        security_deposit: String(d.security_deposit ?? ""),
      });
    }
    setPanel(panel === p ? null : p);
  };

  async function run(fn: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setPanel(null);
      setBed(null); setAmount(""); setReason("");
      setNotice(done);
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(
      () =>
        api(`/residents/${id}`, {
          method: "PATCH",
          json: {
            ...form,
            phone: digits(form.phone).slice(-10),
            monthly_rent: Number(form.monthly_rent),
            security_deposit: form.security_deposit ? Number(form.security_deposit) : undefined,
          },
        }),
      "Details saved.",
    );

  const move = () =>
    bed &&
    run(
      () =>
        api(`/residents/${id}`, {
          method: "PATCH",
          json: {
            room_id: bed.room_id,
            bed_id: bed.id,
            ...(bed.monthly_rent ? { monthly_rent: bed.monthly_rent } : {}),
          },
        }),
      `Moved to room ${bed.room_number}, bed ${bed.bed_number}.`,
    );

  const addDeposit = () =>
    run(
      () =>
        api(`/residents/${id}/deposit`, {
          method: "POST",
          json: { amount: Number(amount).toFixed(2), idempotency_key: depositKey },
        }),
      "Deposit recorded.",
    );

  const verify = () =>
    run(() => api(`/residents/${id}/kyc/verify`, { method: "POST", json: {} }), "KYC verified.");

  const reject = () =>
    run(
      () => api(`/residents/${id}/kyc/reject`, { method: "POST", json: { notes: reason.trim() } }),
      "KYC rejected.",
    );

  const setResidentPassword = () =>
    run(async () => {
      await api(`/residents/${id}/set-password`, { method: "POST", json: { password: newPassword } });
      setNewPassword("");
    }, "Password set. Share it with them yourself. No email is sent.");

  const resendInvite = () =>
    run(() => api(`/residents/${id}/resend-invite`, { method: "POST" }), `Invite email resent to ${d?.email}.`);

  const setAccess = (on: boolean) =>
    run(async () => {
      const res = await api<{ kyc_days_left?: number | null }>(`/residents/${id}/access`, {
        method: "POST",
        json: { enabled: on },
      });
      return res;
    }, on ? "App access turned on." : "App access turned off. They can still sign in to see why and contact you.");

  async function checkout(force = false) {
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ deposit_refund_amount: number; net_payable_by_resident: number }>(
        `/residents/${id}/checkout`,
        { method: "POST", json: { damage_charges: Number(damage || 0), force_checkout: force } },
      );
      setPanel(null);
      setNotice(
        `Checked out. Refund ${rupees(res.deposit_refund_amount)}${
          res.net_payable_by_resident ? `, still owes ${rupees(res.net_payable_by_resident)}` : ""
        }. Bed is free.`,
      );
      refresh();
    } catch (e) {
      const msg = (e as Error).message;
      if (!force && /exceeding/i.test(msg))
        confirmAction(
          "Dues are more than the refund",
          `${msg}\n\nCheck out anyway and record the balance as owed?`,
          "Check out anyway",
          () => checkout(true),
        );
      else setError(msg);
    } finally {
      setBusy(false);
    }
  }

  const d = r.data;
  const active = d?.status === "ACTIVE" || d?.status === "NOTICE_PERIOD";

  return (
    <Screen onRefresh={refresh} refreshing={r.refreshing}>
      <Header
        title={d?.full_name ?? "Resident"}
        sub={d ? `${d.property_name ?? ""}${d.room_number ? `, room ${d.room_number}, bed ${d.bed_number}` : ""}` : undefined}
        action={d ? <Badge label={nice(d.status)} tone={statusTone(d.status)} /> : undefined}
      />
      {notice ? (
        <Card tone="cream" style={{ marginBottom: space(3) }}>
          <Body>{notice}</Body>
        </Card>
      ) : null}
      {error ? (
        <View style={{ marginBottom: space(3) }}>
          <ErrorBox message={error} />
        </View>
      ) : null}
      {r.loading ? (
        <LoadingCards />
      ) : r.error ? (
        <ErrorBox message={r.error} onRetry={r.reload} />
      ) : (
        d && (
          <>
            {/* Top Room & Stay Card */}
            <Card style={{ paddingVertical: space(2) }}>
              <Row label="Room / bed" value={d.room_number ? `Room ${d.room_number}, bed ${d.bed_number}` : "Not assigned"} />
              <Divider />
              <Row
                label="Monthly rent"
                value={d.room_number || d.monthly_rent ? `${rupees(d.monthly_rent)} / mo` : "Set when you assign a bed"}
              />
              <Divider />
              <Row label="Security deposit" value={rupees(Number(d.security_deposit || 0))} />
              <Divider />
              <Row label="Living here since" value={fmtDate(d.check_in_date)} />
              {d.expected_check_out_date ? (
                <>
                  <Divider />
                  <Row label="Expected check-out" value={fmtDate(d.expected_check_out_date)} />
                </>
              ) : null}
              {d.created_at ? (
                <>
                  <Divider />
                  <Row label="Joined on" value={fmtDate(d.created_at)} />
                </>
              ) : null}
            </Card>

            {active ? (
              <View style={{ flexDirection: "row", gap: space(2), marginTop: space(3) }}>
                <Button title="Edit details" variant="secondary" onPress={() => open("edit")} style={{ flex: 1, paddingHorizontal: 0 }} />
                <Button title={d.room_number ? "Move bed" : "Assign bed"} variant="secondary" onPress={() => open("move")} style={{ flex: 1, paddingHorizontal: 0 }} />
                <Button title="Check out" variant="danger" onPress={() => open("checkout")} style={{ flex: 1, paddingHorizontal: 0 }} />
              </View>
            ) : null}

            {panel === "edit" ? (
              <Card style={{ marginTop: space(3) }}>
                <Field label="Full name" value={form.full_name} onChangeText={(t) => setForm({ ...form, full_name: t })} />
                <Field label="Mobile" value={form.phone} onChangeText={(t) => setForm({ ...form, phone: t })} keyboardType="phone-pad" />
                <Field label="Email" value={form.email} onChangeText={(t) => setForm({ ...form, email: t })} autoCapitalize="none" keyboardType="email-address" />
                <Field label="Monthly rent (₹)" value={form.monthly_rent} onChangeText={(t) => setForm({ ...form, monthly_rent: money(t) })} keyboardType="decimal-pad" hint="Applies from the next rent bill." />
                <Field label="Security deposit (₹)" value={form.security_deposit} onChangeText={(t) => setForm({ ...form, security_deposit: money(t) })} keyboardType="decimal-pad" />
                <Body muted style={{ fontSize: 13, marginBottom: space(3) }}>Occupation, gender, date of birth, address and emergency contact come from the resident's own KYC and can't be edited here.</Body>
                <Button title="Save details" onPress={save} loading={busy} disabled={form.full_name.trim().length < 2 || digits(form.phone).length < 10} />
              </Card>
            ) : null}

            {panel === "move" ? (
              <Card style={{ marginTop: space(3), gap: space(3) }}>
                <Text style={[type.label, { color: color.ink }]}>{d.room_number ? "Move to a free bed" : "Pick a bed (rent bills start from the next monthly run)"}</Text>
                <BedPicker propertyId={d.property_id} value={bed?.id ?? ""} onChange={setBed} />
                {bed?.monthly_rent ? <Body muted>Rent will change to {rupees(bed.monthly_rent)} (that bed's rent).</Body> : null}
                <Button title="Move resident" onPress={move} loading={busy} disabled={!bed} />
              </Card>
            ) : null}

            {panel === "checkout" ? (
              <Card style={{ marginTop: space(3), gap: space(2) }}>
                <Text style={[type.label, { color: color.ink }]}>Check out {d.full_name.split(" ")[0]}</Text>
                <Body muted>They get {dep.data ? rupees(Number(dep.data.refund_if_moving_out_today)) : "their share of the deposit"} back, minus unpaid rent and any damage. Their bed becomes free and their login stops working.</Body>
                <View style={{ height: space(2) }} />
                <Field label="Damage charges (₹, optional)" value={damage} onChangeText={(t) => setDamage(money(t))} keyboardType="decimal-pad" />
                <Button title="Confirm check-out" variant="danger" onPress={() => confirmAction("Check out?", `${d.full_name} will be moved out today.`, "Check out", () => checkout(false))} loading={busy} />
              </Card>
            ) : null}

            {/* Comprehensive Resident Details */}
            <H2>Contact and personal details</H2>
            <Card style={{ paddingVertical: space(2) }}>
              <Row label="Mobile" value={d.phone} />
              <Divider />
              <Row label="Email" value={d.email || "-"} />
              <Divider />
              <Row label="Gender" value={d.gender ? nice(d.gender) : "-"} />
              <Divider />
              <Row label="Date of birth" value={d.date_of_birth ? fmtDate(d.date_of_birth) : "-"} />
              <Divider />
              <Row label="Occupation" value={d.occupation || "-"} />
              <Divider />
              <Row
                label="Emergency contact"
                value={
                  d.emergency_contact_name
                    ? `${d.emergency_contact_name}${d.emergency_contact_phone ? `, ${d.emergency_contact_phone}` : ""}`
                    : "-"
                }
              />
              <Divider />
              <Row
                label="Permanent address"
                value={
                  (d.permanent_address || d.address)
                    ? `${d.permanent_address || d.address}${d.pincode ? ` (${d.pincode})` : ""}`
                    : "-"
                }
              />
              <Divider />
              <Row label="ID proof type" value={d.id_proof_type ? nice(d.id_proof_type) : "-"} />
              <Divider />
              <Row label="ID proof number" value={d.id_proof_number_masked || "-"} />
            </Card>

            <H2>Security deposit</H2>
            <Card style={{ gap: space(2) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "baseline" }}>
                <Text style={{ fontSize: 30, fontWeight: "700", letterSpacing: -1, color: color.ink }}>{rupees(Number(dep.data?.deposit_held ?? d.security_deposit ?? 0))}</Text>
                <Body muted>held</Body>
              </View>
              <Body>Refund if they leave today: <Text style={{ fontWeight: "700" }}>{rupees(Number(dep.data?.refund_if_moving_out_today ?? 0))}</Text></Body>
              {dep.data?.entries?.length ? (
                <View style={{ marginTop: space(2) }}>
                  {dep.data.entries.map((e, i) => <Row key={i} label={`${nice(e.type.replace("DEPOSIT_", ""))}, ${fmtDate(e.at)}`} value={rupees(Number(e.amount))} />)}
                </View>
              ) : null}
              {active ? (panel === "deposit" ? (
                <>
                  <Field label="Amount received (₹)" value={amount} onChangeText={(t) => setAmount(money(t))} keyboardType="decimal-pad" />
                  <Button title="Record deposit" onPress={addDeposit} loading={busy} disabled={Number(amount) <= 0} />
                </>
              ) : <Button title="Record deposit received" variant="secondary" onPress={() => { setDepositKey(newFormKey()); open("deposit"); }} />) : null}
            </Card>

            {active ? (
              <Card style={{ marginTop: space(3), gap: space(3) }}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(3) }}>
                  <View style={{ flex: 1, gap: 2 }}>
                    <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>App access</Text>
                    <Body muted style={{ fontSize: 14 }}>
                      {d.portal_enabled
                        ? d.kyc_days_left != null ? `On. KYC must be verified within ${d.kyc_days_left} day${d.kyc_days_left === 1 ? "" : "s"}, or access pauses automatically.` : "On."
                        : d.portal_reason === "KYC_OVERDUE" ? "Paused automatically: KYC wasn't verified in time." : "Paused by you."}
                    </Body>
                  </View>
                  <Switch value={d.portal_enabled} onValueChange={setAccess} disabled={busy} trackColor={{ true: color.accent, false: color.line }} thumbColor={color.card} accessibilityLabel="App access" />
                </View>
                {!d.portal_enabled && d.portal_reason === "KYC_OVERDUE" ? <Body muted style={{ fontSize: 13 }}>Turning it on gives them a fresh deadline. Verifying their KYC also turns it back on.</Body> : null}
                <Divider />
                <Body muted style={{ fontSize: 14 }}>Sign-in: {d.phone}{d.email ? ` or ${d.email}` : ""}.</Body>
                {panel === "password" ? (
                  <>
                    <Field label="New password" value={newPassword} onChangeText={setNewPassword} autoCapitalize="none" hint="At least 8 characters. You share this with them yourself. No email is sent." />
                    <Button title="Set password" onPress={setResidentPassword} loading={busy} disabled={newPassword.trim().length < 8} />
                  </>
                ) : (
                  <View style={{ flexDirection: "row", gap: space(2) }}>
                    <Button title="Set / reset password" variant="secondary" onPress={() => open("password")} style={{ flex: 1, paddingHorizontal: 0 }} />
                    {d.email ? <Button title="Resend invite email" variant="secondary" onPress={resendInvite} loading={busy} style={{ flex: 1, paddingHorizontal: 0 }} /> : null}
                  </View>
                )}
              </Card>
            ) : null}

            {/* KYC & ID Documents moved to very bottom */}
            <H2>ID documents (KYC)</H2>
            <Card style={{ gap: space(2), marginBottom: space(3) }}>
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <Body style={{ fontWeight: "600" }}>KYC verification</Body>
                <View style={{ flexDirection: "row", gap: space(1), alignItems: "center" }}>
                  <Badge label={d.kyc_status === "SUBMITTED" ? "Ready to check" : nice(d.kyc_status ?? "PENDING")} tone={statusTone(d.kyc_status)} />
                  {d.kyc_days_left != null ? <Badge label={d.kyc_days_left > 0 ? `${d.kyc_days_left}d left` : "Overdue"} tone={d.kyc_days_left <= 2 ? (d.kyc_days_left > 0 ? "warn" : "bad") : "neutral"} /> : null}
                </View>
              </View>
              <Divider />
              <Row label="Document type" value={d.id_proof_type ? nice(d.id_proof_type) : "-"} />
              <Divider />
              <Row label="Document number" value={d.id_proof_number_masked || "-"} />
              {d.verified_at ? (
                <>
                  <Divider />
                  <Row label="Verified on" value={fmtDate(d.verified_at)} />
                </>
              ) : null}
            </Card>

            {d.kyc_status === "PENDING" && !d.kyc_submitted ? (
              <Body muted style={{ marginBottom: space(3), fontSize: 14 }}>
                Waiting for {d.full_name.split(" ")[0]} to upload ID documents in the resident app.
              </Body>
            ) : null}

            {(() => {
              const docs = d.kyc_documents ? DOCS.filter(([doc]) => d.kyc_documents!.includes(doc)) : DOCS;
              return (
                <>
                  <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: space(3) }}>
                    {docs.map(([doc, label]) => <KycDoc key={doc} residentId={d.id} doc={doc} label={label} onMissing={onMissing} />)}
                  </ScrollView>
                  {docs.length === 0 || missingDocs >= docs.length ? <Body muted style={{ marginTop: space(2) }}>No document photos uploaded yet.</Body> : null}
                </>
              );
            })()}

            {d.kyc_status !== "VERIFIED" ? (
              <View style={{ gap: space(2), marginTop: space(3) }}>
                <Segmented value={panel === "reject" ? "reject" : "verify"} onChange={(v) => setPanel(v === "reject" ? "reject" : null)} options={[{ value: "verify", label: "Verify" }, { value: "reject", label: "Reject" }]} />
                {panel === "reject" ? (
                  <>
                    <Field label="Reason" value={reason} onChangeText={setReason} placeholder="PAN photo is blurry" />
                    <Button title="Reject documents" variant="danger" onPress={reject} loading={busy} disabled={reason.trim().length < 3} />
                  </>
                ) : <Button title="Mark KYC verified" onPress={verify} loading={busy} />}
              </View>
            ) : null}

            <Button title="Back to residents" variant="ghost" onPress={() => goBack("/owner/residents")} style={{ marginTop: space(6) }} />
          </>
        )
      )}
    </Screen>
  );
}
