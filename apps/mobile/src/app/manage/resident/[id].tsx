import { useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ScrollView, Switch, Text, View } from "react-native";
import { BedPicker, type FreeBed } from "@/components/bed-picker";
import { DatePickerField } from "@/components/date-picker-field";
import { Divider, Header, UndoPanel, confirmAction, digits, goBack, money, nice } from "@/components/kit";
import { toast } from "@/components/motion";
import { Badge, Body, Button, Card, ErrorBox, Field, H2, LoadingCards, Row, Screen, Segmented, statusTone } from "@/components/ui";
import { KycDoc } from "@/components/kyc-doc";
import { newFormKey } from "@/lib/form-key";
import { api } from "@/lib/api";
import { fmtDate, fmtDateDMY, localToday } from "@/lib/dates";
import { useProperties } from "@/lib/owner";
import { useSession } from "@/lib/session";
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
  rent_due_day?: number | null;
  security_deposit?: number;
  status: string;
  kyc_status?: string;
  id_proof_type?: string | null;
  id_proof_number_masked?: string | null;
  date_of_birth?: string | null;
  gender?: string | null;
  occupation?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  house_flat_no?: string | null;
  street?: string | null;
  landmark?: string | null;
  city?: string | null;
  state?: string | null;
  permanent_address?: string | null;
  pincode?: string | null;
  address?: string | null;
  biometric_id?: string | null;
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
  /** The move-out settlement, once they have left. */
  settlement?: {
    check_out_date?: string; deposit_held?: number; kept_by_policy?: number; unpaid_dues?: number; damage_charges?: number;
    damage_reason?: string | null; deducted_from_deposit?: number; refund?: number; balance_owed?: number; advance_credit?: number;
  } | null;
};

type Panel = null | "edit" | "move" | "deposit" | "checkout" | "reject" | "password";

const DOCS = [
  ["aadhaar_front", "Aadhaar front"],
  ["aadhaar_back", "Aadhaar back"],
  ["pan_card", "PAN"],
  ["passport", "Passport"],
  ["resident_selfie", "Selfie"],
] as const;

const ID_TYPES = [
  { value: "", label: "None" },
  { value: "AADHAAR", label: "Aadhaar" },
  { value: "PAN", label: "PAN" },
  { value: "PASSPORT", label: "Passport" },
  { value: "DRIVING_LICENSE", label: "DL" },
  { value: "VOTER_ID", label: "Voter ID" },
] as const;

type EditForm = {
  full_name: string;
  phone: string;
  email: string;
  date_of_birth: string;
  gender: string;
  occupation: string;
  emergency_contact_name: string;
  emergency_contact_phone: string;
  house_flat_no: string;
  street: string;
  landmark: string;
  city: string;
  state: string;
  pincode: string;
  check_in_date: string;
  expected_check_out_date: string;
  monthly_rent: string;
  rent_due_day: string;
  security_deposit: string;
  biometric_id: string;
  id_proof_type: string;
  id_proof_number: string;
};

const EMPTY_FORM: EditForm = {
  full_name: "", phone: "", email: "", date_of_birth: "", gender: "", occupation: "",
  emergency_contact_name: "", emergency_contact_phone: "", house_flat_no: "", street: "",
  landmark: "", city: "", state: "", pincode: "", check_in_date: "", expected_check_out_date: "",
  monthly_rent: "", rent_due_day: "", security_deposit: "", biometric_id: "", id_proof_type: "", id_proof_number: "",
};

const isIsoDate = (v: string) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) return false;
  const dt = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(dt.getTime()) && dt.toISOString().slice(0, 10) === v;
};

const datePart = (v?: string | null) => (v ? String(v).slice(0, 10) : "");

const formFromDetail = (d: Detail): EditForm => {
  const hasDiscreteAddress = !!(d.house_flat_no || d.street || d.landmark || d.city || d.state);
  return {
    full_name: d.full_name || "",
    phone: d.phone || "",
    email: d.email ?? "",
    date_of_birth: datePart(d.date_of_birth),
    gender: d.gender ?? "",
    occupation: d.occupation ?? "",
    emergency_contact_name: d.emergency_contact_name ?? "",
    emergency_contact_phone: d.emergency_contact_phone ?? "",
    house_flat_no: d.house_flat_no ?? "",
    street: hasDiscreteAddress ? (d.street ?? "") : (d.permanent_address ?? d.address ?? ""),
    landmark: d.landmark ?? "",
    city: d.city ?? "",
    state: d.state ?? "",
    pincode: d.pincode ?? "",
    check_in_date: datePart(d.check_in_date),
    expected_check_out_date: datePart(d.expected_check_out_date),
    monthly_rent: String(d.monthly_rent ?? ""),
    rent_due_day: d.rent_due_day != null ? String(d.rent_due_day) : "",
    security_deposit: String(d.security_deposit ?? ""),
    biometric_id: d.biometric_id ?? "",
    id_proof_type: (d.id_proof_type ?? "").toUpperCase(),
    id_proof_number: "",
  };
};

export default function ResidentDetail() {
  const { id, invite } = useLocalSearchParams<{ id: string; invite?: string }>();
  const r = useData<Detail>(`/residents/${id}`);
  const dep = useData<Deposit>(`/residents/${id}/deposit`);
  const role = useSession().me?.role?.name;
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
  const [form, setForm] = useState<EditForm>(EMPTY_FORM);
  const [initialForm, setInitialForm] = useState<EditForm>(EMPTY_FORM);
  const [editBed, setEditBed] = useState<FreeBed | null>(null);
  const [bed, setBed] = useState<FreeBed | null>(null);
  const [amount, setAmount] = useState("");
  const [depositKey, setDepositKey] = useState("");
  const [damage, setDamage] = useState("");
  const [damageReason, setDamageReason] = useState("");
  const [reason, setReason] = useState("");
  const [docStatus, setDocStatus] = useState<{
    residentId?: string;
    loaded: string[];
    missing: string[];
  }>({ loaded: [], missing: [] });
  const markDocLoaded = useCallback((residentId: string, doc: string) => {
    setDocStatus((prev) => {
      const base = prev.residentId === residentId ? prev : { residentId, loaded: [], missing: [] };
      if (base.loaded.includes(doc)) return prev;
      return { residentId, loaded: [...base.loaded, doc], missing: base.missing.filter((x) => x !== doc) };
    });
  }, []);
  const markDocMissing = useCallback((residentId: string, doc: string) => {
    setDocStatus((prev) => {
      const base = prev.residentId === residentId ? prev : { residentId, loaded: [], missing: [] };
      if (base.missing.includes(doc)) return prev;
      return { residentId, loaded: base.loaded.filter((x) => x !== doc), missing: [...base.missing, doc] };
    });
  }, []);
  const refresh = () => {
    r.reload();
    dep.reload();
  };

  const open = (p: Panel) => {
    setError(null);
    setNotice(null);
    if (p === "edit" && r.data) {
      const snap = formFromDetail(r.data);
      setForm(snap);
      setInitialForm(snap);
      setEditBed(null);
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

  const save = () => {
    const cleanName = form.full_name.trim();
    const cleanPhone = digits(form.phone).slice(-10);
    const cleanEmail = form.email.trim().toLowerCase();
    const cleanPin = form.pincode.trim();
    const cleanEmPhone = form.emergency_contact_phone.trim();
    const cleanDob = form.date_of_birth.trim();
    const cleanCheckIn = form.check_in_date.trim();
    const cleanCheckOut = form.expected_check_out_date.trim();
    const cleanDueDay = form.rent_due_day.trim();
    const rentNum = Number(form.monthly_rent);
    const depNum = form.security_deposit.trim() === "" ? undefined : Number(form.security_deposit);

    if (cleanName.length < 2) { setError("Enter the resident's full name."); return; }
    if (cleanPhone.length < 10) { setError("Enter a valid 10-digit mobile number."); return; }
    if (cleanEmail && !/^[^\s@<>"']+@[^\s@<>"']+\.[^\s@<>"']+$/.test(cleanEmail)) { setError("Check the email address."); return; }
    if (cleanDob && !isIsoDate(cleanDob)) { setError("Date of birth must be a valid YYYY-MM-DD date."); return; }
    if (cleanDob && cleanDob > new Date().toISOString().slice(0, 10)) { setError("Date of birth cannot be in the future."); return; }
    if (cleanCheckIn && !isIsoDate(cleanCheckIn)) { setError("Joining date must be a valid date."); return; }
    if (cleanCheckIn && cleanCheckIn > localToday()) { setError("Joining date cannot be in the future."); return; }
    if (cleanCheckOut && !isIsoDate(cleanCheckOut)) { setError("Expected check-out date must be a valid YYYY-MM-DD date."); return; }
    if (cleanEmPhone && digits(cleanEmPhone).length < 10) { setError("Emergency contact phone must be 10 digits."); return; }
    if (cleanPin && !/^\d{6}$/.test(cleanPin)) { setError("PIN code must be 6 digits."); return; }
    if (!Number.isFinite(rentNum) || rentNum < 0) { setError("Enter a valid monthly rent."); return; }
    if (depNum !== undefined && (!Number.isFinite(depNum) || depNum < 0)) { setError("Enter a valid security deposit."); return; }
    if (cleanDueDay && (!/^\d+$/.test(cleanDueDay) || Number(cleanDueDay) < 1 || Number(cleanDueDay) > 28)) { setError("Rent due day must be between 1 and 28."); return; }

    const payload: Record<string, unknown> = {};
    if (cleanName !== initialForm.full_name.trim()) payload.full_name = cleanName;
    if (cleanPhone !== digits(initialForm.phone).slice(-10)) payload.phone = cleanPhone;
    if (cleanEmail !== initialForm.email.trim().toLowerCase()) payload.email = cleanEmail;
    if (cleanDob !== initialForm.date_of_birth.trim()) payload.date_of_birth = cleanDob || null;
    if (form.gender.trim() !== initialForm.gender.trim()) payload.gender = form.gender.trim() || null;
    if (form.occupation.trim() !== initialForm.occupation.trim()) payload.occupation = form.occupation.trim() || null;
    if (form.emergency_contact_name.trim() !== initialForm.emergency_contact_name.trim()) payload.emergency_contact_name = form.emergency_contact_name.trim() || null;
    if (cleanEmPhone !== initialForm.emergency_contact_phone.trim()) payload.emergency_contact_phone = cleanEmPhone ? digits(cleanEmPhone).slice(-10) : null;
    if (form.house_flat_no.trim() !== initialForm.house_flat_no.trim()) payload.house_flat_no = form.house_flat_no.trim() || null;
    if (form.street.trim() !== initialForm.street.trim()) payload.street = form.street.trim() || null;
    if (form.landmark.trim() !== initialForm.landmark.trim()) payload.landmark = form.landmark.trim() || null;
    if (form.city.trim() !== initialForm.city.trim()) payload.city = form.city.trim() || null;
    if (form.state.trim() !== initialForm.state.trim()) payload.state = form.state.trim() || null;
    if (cleanPin !== initialForm.pincode.trim()) payload.pincode = cleanPin || null;
    if (cleanCheckIn && cleanCheckIn !== initialForm.check_in_date.trim()) payload.check_in_date = cleanCheckIn;
    if (cleanCheckOut !== initialForm.expected_check_out_date.trim()) payload.expected_check_out_date = cleanCheckOut || null;
    if (form.monthly_rent.trim() !== initialForm.monthly_rent.trim()) payload.monthly_rent = rentNum;
    if (cleanDueDay !== initialForm.rent_due_day.trim()) payload.rent_due_day = cleanDueDay ? Number(cleanDueDay) : null;
    if (active && depNum !== undefined && form.security_deposit.trim() !== initialForm.security_deposit.trim()) payload.security_deposit = depNum;
    if (form.biometric_id.trim() !== initialForm.biometric_id.trim()) payload.biometric_id = form.biometric_id.trim() || null;
    if (form.id_proof_type !== initialForm.id_proof_type) payload.id_proof_type = form.id_proof_type || null;
    if (form.id_proof_number.trim()) payload.id_proof_number = form.id_proof_number.trim();
    if (active && editBed) {
      payload.room_id = editBed.room_id;
      payload.bed_id = editBed.id;
    }

    if (Object.keys(payload).length === 0) {
      setPanel(null);
      setEditBed(null);
      setNotice("No changes to save.");
      return;
    }

    run(
      async () => {
        await api(`/residents/${id}`, { method: "PATCH", json: payload });
        setEditBed(null);
        toast("Resident details updated");
      },
      "Details saved.",
    );
  };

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
        { method: "POST", json: { damage_charges: Number(damage || 0), damage_reason: damageReason.trim() || undefined, force_checkout: force } },
      );
      setPanel(null);
      setNotice(
        `Checked out. Refund due to them: ${rupees(res.deposit_refund_amount)} (pay it and keep the reference)${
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
  const left = d?.status === "CHECKED_OUT" || d?.status === "MOVED_OUT";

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
            {/* A moved-out resident: what was settled, not their rent and KYC to-dos */}
            {left && dep.data?.settlement ? (() => {
              const st = dep.data.settlement;
              return (
                <Card tone="cream" style={{ paddingVertical: space(2), marginBottom: space(3) }}>
                  <Text style={[type.label, { color: color.ink, paddingVertical: space(1.5) }]}>Moved out on {fmtDate(st.check_out_date ?? d.actual_check_out_date)}</Text>
                  <Row label="Deposit held" value={rupees(Number(st.deposit_held || 0))} />
                  {Number(st.kept_by_policy) > 0 ? <Row label="Kept under the move-out rule" value={rupees(Number(st.kept_by_policy))} /> : null}
                  {Number(st.unpaid_dues) > 0 ? <Row label="Unpaid dues" value={rupees(Number(st.unpaid_dues))} /> : null}
                  {Number(st.damage_charges) > 0 ? <Row label={`Damage${st.damage_reason ? ` (${st.damage_reason})` : ""}`} value={rupees(Number(st.damage_charges))} /> : null}
                  {Number(st.advance_credit) > 0 ? <Row label="Rent paid in advance" value={rupees(Number(st.advance_credit))} /> : null}
                  <Divider />
                  <Row label="Refund due to them" value={rupees(Number(st.refund || 0))} />
                  {Number(st.balance_owed) > 0 ? <Row label="They still owe" value={rupees(Number(st.balance_owed))} /> : null}
                  <UndoPanel role={role} title="Moved out by mistake?" action="Undo move-out"
                    body="Puts them back in their bed with their login, deposit and bills as they were. Not possible once the bed is given to someone else."
                    onUndo={async (reason) => { await api(`/residents/${id}/checkout/undo`, { method: "POST", json: { reason } }); toast("Move-out undone."); r.reload(); dep.reload(); }} />
                </Card>
              );
            })() : null}
            {/* Top Room & Stay Card */}
            <Card style={{ paddingVertical: space(2) }}>
              <Row label="Room / bed" value={d.room_number ? `Room ${d.room_number}, bed ${d.bed_number}` : "Not assigned"} />
              <Divider />
              <Row
                label={left ? "Last monthly rent" : "Monthly rent"}
                value={d.room_number || d.monthly_rent ? `${rupees(d.monthly_rent)} / mo` : left ? "-" : "Set when you assign a bed"}
              />
              <Divider />
              <Row label="Security deposit" value={rupees(Number(d.security_deposit || 0))} />
              <Divider />
              <Row label="Living here since" value={fmtDateDMY(d.check_in_date)} />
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

            {d.status !== "PENDING_APPROVAL" && d.status !== "REJECTED" ? (
              <View style={{ flexDirection: "row", gap: space(2), marginTop: space(3) }}>
                <Button title="Edit details" variant="secondary" onPress={() => open("edit")} style={{ flex: 1, paddingHorizontal: 0 }} />
                {active ? (
                  <>
                    <Button title={d.room_number ? "Move bed" : "Assign bed"} variant="secondary" onPress={() => open("move")} style={{ flex: 1, paddingHorizontal: 0 }} />
                    <Button title="Check out" variant="danger" onPress={() => open("checkout")} style={{ flex: 1, paddingHorizontal: 0 }} />
                  </>
                ) : null}
              </View>
            ) : null}

            {panel === "edit" ? (
              <Card style={{ marginTop: space(3) }}>
                <Text style={[type.label, { color: color.ink, marginBottom: space(3), fontSize: 16 }]}>Edit resident details</Text>
                <Field label="Full name" value={form.full_name} onChangeText={(t) => setForm({ ...form, full_name: t })} />
                <Field label="Mobile" value={form.phone} onChangeText={(t) => setForm({ ...form, phone: t })} keyboardType="phone-pad" />
                <Field label="Email" value={form.email} onChangeText={(t) => setForm({ ...form, email: t })} autoCapitalize="none" keyboardType="email-address" />
                <Field label="Date of birth" value={form.date_of_birth} onChangeText={(t) => setForm({ ...form, date_of_birth: t })} placeholder="YYYY-MM-DD" />
                <Field label="Gender" value={form.gender} onChangeText={(t) => setForm({ ...form, gender: t })} placeholder="e.g. Male, Female, Other" />
                <Field label="Occupation" value={form.occupation} onChangeText={(t) => setForm({ ...form, occupation: t })} />
                <Field label="Emergency contact name" value={form.emergency_contact_name} onChangeText={(t) => setForm({ ...form, emergency_contact_name: t })} />
                <Field label="Emergency contact phone" value={form.emergency_contact_phone} onChangeText={(t) => setForm({ ...form, emergency_contact_phone: t })} keyboardType="phone-pad" />
                <Divider />
                <View style={{ height: space(3) }} />
                <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Permanent address</Text>
                <Field label="House / Flat no." value={form.house_flat_no} onChangeText={(t) => setForm({ ...form, house_flat_no: t })} />
                <Field label="Street" value={form.street} onChangeText={(t) => setForm({ ...form, street: t })} />
                <Field label="Landmark" value={form.landmark} onChangeText={(t) => setForm({ ...form, landmark: t })} />
                <Field label="City" value={form.city} onChangeText={(t) => setForm({ ...form, city: t })} />
                <Field label="State" value={form.state} onChangeText={(t) => setForm({ ...form, state: t })} />
                <Field label="PIN code" value={form.pincode} onChangeText={(t) => setForm({ ...form, pincode: digits(t).slice(0, 6) })} keyboardType="number-pad" />
                <Divider />
                <View style={{ height: space(3) }} />
                <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Stay & billing</Text>
                <DatePickerField label="Joining date" value={form.check_in_date} onChange={(v) => setForm({ ...form, check_in_date: v })} minDate="1990-01-01" maxDate={localToday()} />
                <Field label="Expected check-out date" value={form.expected_check_out_date} onChangeText={(t) => setForm({ ...form, expected_check_out_date: t })} placeholder="YYYY-MM-DD (optional)" />
                <Field label="Monthly rent (₹)" value={form.monthly_rent} onChangeText={(t) => setForm({ ...form, monthly_rent: money(t) })} keyboardType="decimal-pad" hint="Applies from the next rent bill." />
                <Field label="Rent due day (1-28)" value={form.rent_due_day} onChangeText={(t) => setForm({ ...form, rent_due_day: digits(t).slice(0, 2) })} keyboardType="number-pad" placeholder="Leave blank for default" />
                {active ? <Field label="Security deposit (₹)" value={form.security_deposit} onChangeText={(t) => setForm({ ...form, security_deposit: money(t) })} keyboardType="decimal-pad" /> : null}
                <Field label="Biometric ID" value={form.biometric_id} onChangeText={(t) => setForm({ ...form, biometric_id: t })} placeholder="Optional" />
                {active ? (
                  <View style={{ marginBottom: space(4), gap: space(2) }}>
                    <Text style={[type.label, { color: color.ink }]}>Room / bed{d.room_number ? ` (currently Room ${d.room_number}, bed ${d.bed_number})` : ""}</Text>
                    <BedPicker propertyId={d.property_id} value={editBed?.id ?? ""} onChange={setEditBed} />
                    {editBed ? <Body muted style={{ fontSize: 13 }}>Will move to Room {editBed.room_number}, bed {editBed.bed_number}.</Body> : null}
                  </View>
                ) : null}
                <Divider />
                <View style={{ height: space(3) }} />
                <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>ID document details</Text>
                <View style={{ marginBottom: space(3) }}>
                  <Segmented value={form.id_proof_type} onChange={(v) => setForm({ ...form, id_proof_type: v })} options={[...ID_TYPES]} />
                </View>
                <Field label="ID proof number" value={form.id_proof_number} onChangeText={(t) => setForm({ ...form, id_proof_number: t })} placeholder={d.id_proof_number_masked ? `Leave blank to keep ${d.id_proof_number_masked}` : "Optional"} autoCapitalize="characters" hint="Stored masked for security." />
                {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}
                <View style={{ flexDirection: "row", gap: space(2) }}>
                  <Button title="Save details" onPress={save} loading={busy} style={{ flex: 1 }} />
                  <Button title="Cancel" variant="secondary" onPress={() => { setPanel(null); setEditBed(null); setError(null); }} disabled={busy} />
                </View>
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
                {Number(damage) > 0 ? (
                  <Field label="What is the damage charge for?" value={damageReason} onChangeText={setDamageReason} placeholder="e.g. Broken wardrobe door" maxLength={300} />
                ) : null}
                <Button title="Confirm check-out" variant="danger" disabled={Number(damage) > 0 && damageReason.trim().length < 3}
                  onPress={() => confirmAction("Check out?", `${d.full_name} will be moved out today.`, "Check out", () => checkout(false))} loading={busy} />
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
              {d.rent_due_day != null ? (
                <>
                  <Divider />
                  <Row label="Rent due day" value={`Day ${d.rent_due_day}`} />
                </>
              ) : null}
              {d.biometric_id ? (
                <>
                  <Divider />
                  <Row label="Biometric ID" value={d.biometric_id} />
                </>
              ) : null}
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
                  {dep.data.entries.map((e, i) => <Row key={i} label={`${e.type === "DEPOSIT_REFUNDED" ? "Refund due" : nice(e.type.replace("DEPOSIT_", ""))}, ${fmtDate(e.at)}`} value={rupees(Number(e.amount))} />)}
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

            {(() => {
              const hasServerDocs = Array.isArray(d.kyc_documents);
              const rawServerDocs = hasServerDocs
                ? Array.from(
                    new Set(
                      d.kyc_documents!
                        .filter((doc): doc is string => typeof doc === "string" && doc.trim().length > 0)
                        .map((doc) => doc.trim()),
                    ),
                  )
                : [];
              const docs = hasServerDocs ? DOCS.filter(([doc]) => rawServerDocs.includes(doc)) : DOCS;
              const currentLoaded = docStatus.residentId === d.id ? docStatus.loaded : [];
              const currentMissing = docStatus.residentId === d.id ? docStatus.missing : [];
              const missingCount = docs.filter(([doc]) => currentMissing.includes(doc)).length;
              const uploadedDocNames = hasServerDocs
                ? [
                    ...DOCS.filter(([doc]) => rawServerDocs.includes(doc)).map(([, label]) => label),
                    ...rawServerDocs.filter((doc) => !DOCS.some(([key]) => key === doc)).map((doc) => nice(doc)),
                  ]
                : DOCS.filter(([doc]) => currentLoaded.includes(doc)).map(([, label]) => label);

              return (
                <>
                  {/* KYC & ID Documents moved to very bottom */}
                  <H2>ID documents (KYC)</H2>
                  <Card style={{ gap: space(2), marginBottom: space(3) }}>
                    <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                      <Body style={{ fontWeight: "600" }}>KYC verification</Body>
                      <View style={{ flexDirection: "row", gap: space(1), alignItems: "center" }}>
                        <Badge label={d.kyc_status === "SUBMITTED" ? "Ready to check" : nice(d.kyc_status ?? "PENDING")} tone={statusTone(d.kyc_status)} />
                        {!left && d.kyc_days_left != null ? <Badge label={d.kyc_days_left > 0 ? `${d.kyc_days_left}d left` : "Overdue"} tone={d.kyc_days_left <= 2 ? (d.kyc_days_left > 0 ? "warn" : "bad") : "neutral"} /> : null}
                      </View>
                    </View>
                    <Divider />
                    <Row label="Document type" value={uploadedDocNames.length ? uploadedDocNames.join(", ") : "-"} />
                    {d.verified_at ? (
                      <>
                        <Divider />
                        <Row label="Verified on" value={fmtDate(d.verified_at)} />
                      </>
                    ) : null}
                  </Card>

                  {!left && d.kyc_status === "PENDING" && !d.kyc_submitted ? (
                    <Body muted style={{ marginBottom: space(3), fontSize: 14 }}>
                      Waiting for {d.full_name.split(" ")[0]} to upload ID documents in the resident app.
                    </Body>
                  ) : null}

                  <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: space(3) }}>
                    {docs.map(([doc, label]) => (
                      <KycDoc
                        key={`${d.id}-${doc}`}
                        residentId={d.id}
                        doc={doc}
                        label={label}
                        onLoaded={() => markDocLoaded(d.id, doc)}
                        onMissing={() => markDocMissing(d.id, doc)}
                      />
                    ))}
                  </ScrollView>
                  {docs.length === 0 || missingCount >= docs.length ? <Body muted style={{ marginTop: space(2) }}>No document photos uploaded yet.</Body> : null}
                </>
              );
            })()}

            {d.kyc_status === "VERIFIED" && !left ? (
              <UndoPanel role={role} title="Verified by mistake?" action="Undo KYC approval"
                body="Their KYC goes back to waiting for your check, with a fresh deadline."
                onUndo={async (reason) => { await api(`/residents/${id}/kyc/undo`, { method: "POST", json: { reason } }); toast("KYC approval undone."); r.reload(); }} />
            ) : null}
            {d.kyc_status !== "VERIFIED" && !left ? (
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
