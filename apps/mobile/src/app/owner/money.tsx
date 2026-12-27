import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { ArrowCounterClockwise, CheckCircle, FilePdf, MagnifyingGlass, Phone, Plus, Receipt, Wallet, WhatsappLogo, X } from "@/components/icons";
import { DatePickerField } from "@/components/date-picker-field";
import { Header, NoPropertyState, PropertyPicker, SmallButton, UndoPanel, money, nice } from "@/components/kit";
import { Reveal, toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, LoadingCards, Screen, Segmented, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { downloadProtected } from "@/lib/download";
import { fmtDate, fmtDateDMY, localToday, monthName, indiaDay } from "@/lib/dates";
import { newFormKey } from "@/lib/form-key";
import { MAX_FONT_SCALE, useFontScale, useWide } from "@/lib/layout";
import { fx } from "@/lib/fx";
import { listOf, useProperties } from "@/lib/owner";
import { callPhone, openWhatsapp, telUrl, whatsappUrl } from "@/lib/phone";
import { useTheme } from "@/lib/theme-context";
import { color, radius, rupees, space, type } from "@/lib/theme";
import { fetchAll, useData, usePaged } from "@/lib/use-data";

type OverviewData = {
  homes: { id: string; name: string; collected_this_month: number; rent_due: number }[];
  totals: { collected_this_month: number; rent_due: number };
};
type Invoice = { id: string; invoice_number: string; billing_month: string; invoice_type: string; amount: number; paid_amount: number; due_date: string; status: string; resident_id: string; resident_name?: string; room_number?: string };
type Res = { id: string; full_name: string; room_number?: string; phone?: string; monthly_rent?: number; security_deposit?: number };
type Hist = { id: string; resident_id?: string; resident_name?: string; room_number?: string; invoice_number?: string; billing_month?: string; amount: number; payment_mode: string; status: string; paid_at?: string; created_at: string; transaction_ref?: string | null; bank_reference?: string | null; utr_number?: string | null; receipt_id?: string | null; receipt_number?: string | null; is_settled?: boolean; notes?: string | null };
type PendingPayment = {
  id: string;
  payment_number?: string;
  amount: number;
  status: string;
  payment_mode?: string;
  resident_id?: string;
  resident_name?: string;
  room_number?: string;
  invoice_number?: string;
  billing_month?: string;
  notes?: string | null;
  created_at?: string;
  is_settled?: boolean;
  /** The resident said they paid (always true for cash). An unreported UPI attempt is not money to look for. */
  reported_paid?: boolean;
  resident_reference?: string | null;
};

const OPEN = ["PENDING", "PARTIALLY_PAID", "OVERDUE"];
const isCashPay = (p: PendingPayment) => (p.payment_mode ?? "").toUpperCase() === "CASH";
/** Waiting for the owner: cash, or UPI the resident reported as paid. */
const needsCheck = (p: PendingPayment) =>
  !p.is_settled && (p.status ?? "").toUpperCase() === "PENDING_VERIFICATION" && (isCashPay(p) || p.reported_paid !== false);
const utrProblem = (s: string) => {
  const ref = s.replace(/\s+/g, "");
  if (!ref) return "Enter the UPI reference (UTR) from your bank app.";
  if (/^\d+$/.test(ref) && ref.length !== 12) return `A UTR has 12 digits. This one has ${ref.length}.`;
  return null;
};
const today = localToday;

const shortMonth = (ym?: string | null) => {
  if (!ym) return "-";
  const iso = ym.slice(0, 7);
  if (!/^\d{4}-\d{2}$/.test(iso)) return ym;
  return new Date(`${iso}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
};

const datePart = (iso?: string | null) => indiaDay(iso) ?? "";

const inDateRange = (rawDate: string | null | undefined, fromDate: string, toDate: string) => {
  if (!fromDate && !toDate) return true;
  const d = datePart(rawDate);
  if (!d) return false;
  if (fromDate && d < fromDate) return false;
  if (toDate && d > toDate) return false;
  return true;
};

/** A polite, pre-filled rent reminder to send the resident on WhatsApp. */
const reminder = (name: string, amount: number, due: string, month: string) =>
  `Hi ${name.split(" ")[0]}, a friendly reminder that ${rupees(amount)} for ${month} was due on ${fmtDate(due)}. You can pay by UPI from the Smart Group PGs app. Thank you!`;

/** Lookup resident record by id first, falling back to unambiguous name match. */
function buildResidentLookup(residents: Res[]) {
  const byId = new Map<string, Res>();
  const byName = new Map<string, Res[]>();
  for (const r of residents) {
    byId.set(r.id, r);
    const key = (r.full_name ?? "").trim().toLowerCase();
    if (key) byName.set(key, [...(byName.get(key) ?? []), r]);
  }
  return (id?: string | null, name?: string | null): Res | undefined => {
    if (id && byId.has(id)) return byId.get(id);
    const key = (name ?? "").trim().toLowerCase();
    const list = key ? byName.get(key) : undefined;
    return list?.length === 1 ? list[0] : undefined;
  };
}

/** Find a resident by typing their name instead of scrolling a chip list. */
function ResidentSearchPicker({ residents, value, onChange }: { residents: Res[]; value: string; onChange: (id: string) => void }) {
  const [q, setQ] = useState("");
  const picked = residents.find((r) => r.id === value);
  if (picked && !q) {
    return (
      <Pressable onPress={() => onChange("")} style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", minHeight: 50, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, backgroundColor: color.card, paddingHorizontal: space(4) }}>
        <Text style={[type.body, { color: color.ink, flex: 1, marginRight: space(2) }]} numberOfLines={1}>{picked.full_name}{picked.room_number ? `, room ${picked.room_number}` : ""}</Text>
        <Text style={[type.small, { color: color.ink3, fontWeight: "600" }]}>Change</Text>
      </Pressable>
    );
  }
  const t = q.trim().toLowerCase();
  const matches = t ? residents.filter((r) => r.full_name.toLowerCase().includes(t) || (r.room_number ?? "").toLowerCase().includes(t)) : residents;
  return (
    <View style={{ gap: space(2) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), minHeight: 50 }}>
        <MagnifyingGlass size={18} color={color.ink3} />
        <TextInput value={q} onChangeText={setQ} placeholder="Search resident by name or room" placeholderTextColor={color.ink3} style={{ flex: 1, fontSize: 16, color: color.ink }} autoFocus />
      </View>
      <ScrollView style={{ maxHeight: 220 }}>
        {matches.length ? matches.map((r) => (
          <Pressable key={r.id} onPress={() => { onChange(r.id); setQ(""); }} style={{ paddingVertical: space(3), borderBottomWidth: 1, borderBottomColor: color.line }}>
            <Text style={[type.body, { color: color.ink }]}>{r.full_name}{r.room_number ? `, room ${r.room_number}` : ""}</Text>
          </Pressable>
        )) : <Body muted style={{ paddingVertical: space(3) }}>No matches.</Body>}
      </ScrollView>
    </View>
  );
}

const BASE_COL = {
  resident: 140,
  room: 76,
  month: 96,
  rent: 102,
  paid: 92,
  mode: 106,
  status: 132,
  actions: 196,
  receipt: 72,
};

/** Column widths grow with the phone's text size so scaled text is not cut off; these tables
 * already scroll sideways. */
function useCols(): typeof BASE_COL {
  const scale = useFontScale();
  if (scale === 1) return BASE_COL;
  const out = { ...BASE_COL };
  for (const k of Object.keys(out) as (keyof typeof BASE_COL)[]) out[k] = Math.round(out[k] * scale);
  return out;
}

function PendingTab({
  propertyId,
  search,
  fromDate,
  toDate,
  onUpdated,
}: {
  propertyId: string;
  search: string;
  fromDate: string;
  toDate: string;
  onUpdated?: () => void;
}) {
  const COL = useCols();
  const inv = useData<Invoice[]>(`/invoices?property_id=${propertyId}`);
  const pendingPay = useData<{ items: PendingPayment[] }>(`/payments?property_id=${propertyId}&page_size=100`);
  const living = useData<Res[]>(`/residents?status=ACTIVE&property_id=${propertyId}`, fetchAll);
  const leaving = useData<Res[]>(`/residents?status=NOTICE_PERIOD&property_id=${propertyId}`, fetchAll);
  const residents = [...(living.data ?? []), ...(leaving.data ?? [])];
  const findRes = buildResidentLookup(residents);
  const residentsError = living.error ?? leaving.error;
  const [open, setOpen] = useState<string | null>(null);
  const [pay, setPay] = useState({ amount: "", mode: "CASH", ref: "", key: "" });
  const [bill, setBill] = useState<null | { mode: "bill" | "collect_cash"; resident: string; type: string; amount: string; due: string; notes: string; key: string }>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const q = search.trim().toLowerCase();
  const dues = (inv.data ?? [])
    .filter((i) => OPEN.includes(i.status))
    .filter((i) => {
      if (!inDateRange(i.due_date, fromDate, toDate)) return false;
      if (!q) return true;
      const res = findRes(i.resident_id, i.resident_name);
      return (
        (i.resident_name ?? "").toLowerCase().includes(q) ||
        (i.room_number ?? res?.room_number ?? "").toLowerCase().includes(q) ||
        (i.invoice_number ?? "").toLowerCase().includes(q)
      );
    })
    .sort((a, b) => a.due_date.localeCompare(b.due_date));

  const awaiting = listOf<PendingPayment>(pendingPay.data as never)
    .filter(needsCheck)
    .filter((p) => {
      if (!inDateRange(p.created_at, fromDate, toDate)) return false;
      if (!q) return true;
      const res = findRes(p.resident_id, p.resident_name);
      return (
        (p.resident_name ?? "").toLowerCase().includes(q) ||
        (p.room_number ?? res?.room_number ?? "").toLowerCase().includes(q) ||
        (p.invoice_number ?? "").toLowerCase().includes(q) ||
        (p.payment_number ?? "").toLowerCase().includes(q)
      );
    });

  const activeInvoice = open ? dues.find((i) => i.id === open) : undefined;
  /** Money a resident says they already paid on this bill: taking cash too would collect it twice. */
  const waitingOn = (i: Invoice) => listOf<PendingPayment>(pendingPay.data as never)
    .filter((p) => needsCheck(p) && p.resident_id === i.resident_id && (p.billing_month ?? "") === (i.billing_month ?? ""))
    .reduce((sum, p) => sum + Number(p.amount || 0), 0);

  async function collect(i: Invoice): Promise<boolean> {
    setBusy(true); setError(null);
    try {
      const r = await api<{ receipt_number: string; remaining_balance: number }>("/payments/collect", {
        method: "POST",
        json: {
          resident_id: i.resident_id,
          invoice_id: i.id,
          property_id: propertyId,
          collect_amount: Number(pay.amount).toFixed(2),
          payment_mode: pay.mode,
          transaction_reference: pay.ref.trim() || null,
          idempotency_key: pay.key,
        },
      });
      setOpen(null);
      toast(`Payment saved, receipt ${r.receipt_number}${r.remaining_balance > 0 ? `. ${rupees(r.remaining_balance)} still due` : ""}`);
      inv.reload();
      pendingPay.reload();
      onUpdated?.();
      return true;
    } catch (e) { setError((e as Error).message); return false; } finally { setBusy(false); }
  }

  async function createBill() {
    if (!bill) return;
    setBusy(true); setError(null);
    try {
      if (bill.mode === "collect_cash") {
        await api("/payments/cash/request", {
          method: "POST",
          json: {
            property_id: propertyId,
            resident_id: bill.resident,
            invoice_type: "RENT",
            payment_mode: "CASH",
            amount: Number(bill.amount).toFixed(2),
            due_date: bill.due,
            notes: bill.notes.trim() || null,
            idempotency_key: bill.key,
          },
        });
        setBill(null);
        toast("Cash recorded and the bill updated.");
        inv.reload();
        pendingPay.reload();
        onUpdated?.();
      } else {
        await api("/invoices", {
          method: "POST",
          json: {
            property_id: propertyId,
            resident_id: bill.resident,
            invoice_type: bill.type,
            amount: Number(bill.amount),
            due_date: bill.due,
            billing_month: bill.due.slice(0, 7),
            notes: bill.notes.trim() || null,
            idempotency_key: bill.key,
          },
        });
        setBill(null);
        toast("Bill created. The resident sees it in their app.");
        inv.reload();
        onUpdated?.();
      }
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  const headerCell = (label: string, width: number, align: "left" | "right" | "center" = "left", grow = false) => (
    <Text style={[type.small, grow ? { flex: 1, minWidth: width } : { width }, { color: color.ink3, fontWeight: "700", textAlign: align }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{label}</Text>
  );

  return (
    <>
      <View style={{ flexDirection: "row", flexWrap: "wrap", justifyContent: "flex-end", alignItems: "center", marginBottom: space(3), gap: space(2) }}>
        <SmallButton label="Collect Cash" tone="light" icon={<Wallet size={16} color={color.ink} />} onPress={() => { setError(null); setOpen(null); setBill({ mode: "collect_cash", resident: "", type: "RENT", amount: "", due: today(), notes: "", key: newFormKey() }); }} />
        <SmallButton label="New bill" tone="light" icon={<Plus size={16} color={color.ink} />} onPress={() => { setError(null); setOpen(null); setBill({ mode: "bill", resident: "", type: "ELECTRICITY", amount: "", due: today(), notes: "", key: newFormKey() }); }} />
      </View>

      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}
      {bill && residentsError ? <View style={{ marginBottom: space(3) }}><ErrorBox message={residentsError} onRetry={() => { living.reload(); leaving.reload(); }} /></View> : null}

      {bill ? (
        <Card style={{ marginBottom: space(3) }}>
          <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Resident</Text>
          <ResidentSearchPicker residents={residents} value={bill.resident} onChange={(id) => setBill({ ...bill, resident: id })} />
          <View style={{ height: space(3) }} />
          <Segmented
            value={bill.mode === "collect_cash" ? "RENT" : bill.type}
            onChange={(v) => setBill({ ...bill, type: bill.mode === "collect_cash" ? "RENT" : v })}
            options={(bill.mode === "collect_cash" ? ["RENT"] : ["RENT", "MAINTENANCE", "ELECTRICITY", "PENALTY"]).map((t) => ({ value: t, label: nice(t) }))}
          />
          <View style={{ height: space(3) }} />
          <Field label="Amount (₹)" value={bill.amount} onChangeText={(t) => setBill({ ...bill, amount: money(t) })} keyboardType="decimal-pad" />
          <DatePickerField label="Due date" value={bill.due} onChange={(v) => setBill({ ...bill, due: v })} />
          <Field label="Note (optional)" value={bill.notes} onChangeText={(t) => setBill({ ...bill, notes: t })} placeholder={bill.mode === "collect_cash" ? "Cash received for rent" : "December meter reading"} />
          <Button title={bill.mode === "collect_cash" ? "Collect Cash" : "Create bill"} onPress={createBill} loading={busy} disabled={!bill.resident || Number(bill.amount) <= 0 || !/^\d{4}-\d{2}-\d{2}$/.test(bill.due)} />
          <Button title="Cancel" variant="ghost" onPress={() => setBill(null)} />
        </Card>
      ) : null}

      {activeInvoice ? (() => {
        const bal = activeInvoice.amount - activeInvoice.paid_amount;
        return (
          <Card style={{ marginBottom: space(3), gap: space(2) }}>
            <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>
              Collect: {activeInvoice.resident_name ?? "Resident"} · {nice(activeInvoice.invoice_type)} ({shortMonth(activeInvoice.billing_month)})
            </Text>
            <Body muted>Balance due: {rupees(bal)}</Body>
            {waitingOn(activeInvoice) > 0 ? (
              <ErrorBox message={`${activeInvoice.resident_name ?? "This resident"} says they already paid ${rupees(waitingOn(activeInvoice))} for this bill. Check it under Confirm before taking cash, or you may collect it twice.`} />
            ) : null}
            <Field label="Amount received (₹)" value={pay.amount} onChangeText={(t) => setPay({ ...pay, amount: money(t) })} keyboardType="decimal-pad" />
            <Segmented value={pay.mode} onChange={(v) => setPay({ ...pay, mode: v })} options={[{ value: "CASH", label: "Cash" }, { value: "UPI", label: "UPI" }]} />
            <View style={{ height: space(2) }} />
            {pay.mode !== "CASH" ? <Field label="Reference / UTR" value={pay.ref} onChangeText={(t) => setPay({ ...pay, ref: t })} autoCapitalize="characters" /> : null}
            <View style={{ flexDirection: "row", gap: space(2) }}>
              <Button title="Save payment" onPress={() => collect(activeInvoice)} loading={busy} disabled={Number(pay.amount) <= 0 || Number(pay.amount) > bal || (pay.mode !== "CASH" && pay.ref.trim().length < 4)} style={{ flex: 1 }} />
              <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} />
            </View>
          </Card>
        );
      })() : null}

      {inv.loading ? <LoadingCards /> : inv.error && !inv.isEmptyError ? <ErrorBox message={inv.error} onRetry={inv.reload} /> : dues.length || awaiting.length ? (
        <View style={{ gap: space(3) }}>
          {dues.length ? (
            <Card style={{ paddingVertical: space(2), paddingHorizontal: 0 }}>
              <ScrollView horizontal showsHorizontalScrollIndicator contentContainerStyle={{ paddingHorizontal: space(3.5), flexGrow: 1 }}>
                <View style={{ flexGrow: 1 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.line }}>
                    {headerCell("Resident", COL.resident, "left", true)}
                    {headerCell("Room No.", COL.room, "center")}
                    {headerCell("Month", COL.month, "center")}
                    {headerCell("Monthly Rent", COL.rent, "right")}
                    {headerCell("Paid", COL.paid, "right")}
                    {headerCell("Payment Mode", COL.mode, "center")}
                    {headerCell("Actions", COL.actions, "right")}
                  </View>
                  {dues.map((i, idx) => {
                    const res = findRes(i.resident_id, i.resident_name);
                    const bal = Math.max(0, i.amount - i.paid_amount);
                    const roomNo = i.room_number || res?.room_number || "-";
                    const monthlyRent = res?.monthly_rent ?? (i.invoice_type === "RENT" ? i.amount : undefined);
                    const phone = res?.phone ?? "";
                    const text = reminder(i.resident_name ?? "there", bal, i.due_date, monthName(i.billing_month));
                    const late = Math.round((Date.parse(today()) - Date.parse(i.due_date.slice(0, 10))) / 86_400_000);
                    const iconBtn = { width: 34, height: 34, borderRadius: radius.sm, borderWidth: 1, borderColor: color.line, alignItems: "center" as const, justifyContent: "center" as const };
                    return (
                      <Reveal key={i.id} index={idx} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
                        <View style={{ flex: 1, minWidth: COL.resident }}>
                          <Text style={[type.label, { color: color.ink }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{i.resident_name ?? "Resident"}</Text>
                          <Text style={[type.small, { color: late > 0 ? color.bad : color.ink3, fontSize: 12 }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>
                            {late > 0 ? `${late}d late` : `Due ${fmtDateDMY(i.due_date)}`} · {rupees(bal)}
                          </Text>
                        </View>
                        <Text style={[type.small, { width: COL.room, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{roomNo}</Text>
                        <Text style={[type.small, { width: COL.month, color: color.ink2, textAlign: "center" }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{shortMonth(i.billing_month)}</Text>
                        <Text style={[type.small, { width: COL.rent, color: color.ink, fontWeight: "600", textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{monthlyRent !== undefined ? rupees(monthlyRent) : "-"}</Text>
                        <Text style={[type.small, { width: COL.paid, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{rupees(i.paid_amount)}</Text>
                        <View style={{ width: COL.mode, alignItems: "center" }}>
                          <Badge label={waitingOn(i) > 0 ? `${rupees(waitingOn(i))} to confirm` : i.paid_amount > 0 ? "Part paid" : "Unpaid"} tone={waitingOn(i) > 0 ? "neutral" : "warn"} />
                        </View>
                        <View style={{ width: COL.actions, flexDirection: "row", justifyContent: "flex-end", alignItems: "center", gap: space(1.5) }}>
                          <SmallButton label="Collect Cash" tone="light" onPress={() => { setBill(null); setOpen(i.id); setPay({ amount: String(bal), mode: "CASH", ref: "", key: newFormKey() }); setError(null); }} />
                          {whatsappUrl(phone, text) ? (
                            <Pressable {...fx("hover")} onPress={() => openWhatsapp(phone, text, () => toast("Couldn't open WhatsApp", "error"))} accessibilityRole="button" accessibilityLabel={`Send ${i.resident_name ?? "resident"} a WhatsApp reminder`} style={iconBtn}>
                              <WhatsappLogo size={17} color={color.ok} weight="fill" />
                            </Pressable>
                          ) : null}
                          {telUrl(phone) ? (
                            <Pressable {...fx("hover")} onPress={() => callPhone(phone)} accessibilityRole="button" accessibilityLabel={`Call ${i.resident_name ?? "resident"}`} style={iconBtn}>
                              <Phone size={15} color={color.ink2} />
                            </Pressable>
                          ) : null}
                        </View>
                      </Reveal>
                    );
                  })}
                </View>
              </ScrollView>
            </Card>
          ) : null}

          {awaiting.length ? (
            <Card style={{ paddingVertical: space(2), paddingHorizontal: 0 }}>
              <Text style={[type.label, { color: color.ink, paddingHorizontal: space(3.5), paddingBottom: space(2) }]}>Waiting for you to confirm (check your bank or cash, then confirm under Confirm)</Text>
              <ScrollView horizontal showsHorizontalScrollIndicator contentContainerStyle={{ paddingHorizontal: space(3.5), flexGrow: 1 }}>
                <View style={{ flexGrow: 1 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.line }}>
                    {headerCell("Resident", COL.resident, "left", true)}
                    {headerCell("Room No.", COL.room, "center")}
                    {headerCell("Month", COL.month, "center")}
                    {headerCell("Monthly Rent", COL.rent, "right")}
                    {headerCell("Paid", COL.paid, "right")}
                    {headerCell("Payment Mode", COL.mode, "center")}
                    {headerCell("Status", COL.status, "right")}
                  </View>
                  {awaiting.map((p, idx) => {
                    const res = findRes(p.resident_id, p.resident_name);
                    const modeUpper = (p.payment_mode ?? "").toUpperCase();
                    return (
                      <View key={p.id} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
                        <View style={{ flex: 1, minWidth: COL.resident }}>
                          <Text style={[type.label, { color: color.ink }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{p.resident_name ?? "Resident"}</Text>
                          <Text style={[type.small, { color: color.ink3, fontSize: 12 }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{fmtDateDMY(p.created_at)}</Text>
                        </View>
                        <Text style={[type.small, { width: COL.room, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{p.room_number || res?.room_number || "-"}</Text>
                        <Text style={[type.small, { width: COL.month, color: color.ink2, textAlign: "center" }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{shortMonth(p.billing_month || datePart(p.created_at))}</Text>
                        <Text style={[type.small, { width: COL.rent, color: color.ink, fontWeight: "600", textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{res?.monthly_rent !== undefined ? rupees(res.monthly_rent) : "-"}</Text>
                        <Text style={[type.small, { width: COL.paid, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{rupees(p.amount)}</Text>
                        <Text style={[type.small, { width: COL.mode, color: color.ink2, textAlign: "center" }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{nice(p.payment_mode) || "-"}</Text>
                        <View style={{ width: COL.status, alignItems: "flex-end" }}>
                          <View><Badge label={modeUpper === "CASH" ? "Cash · to confirm" : "Waiting for you to confirm"} tone="warn" /></View>
                        </View>
                      </View>
                    );
                  })}
                </View>
              </ScrollView>
            </Card>
          ) : null}
        </View>
      ) : (
        <Empty
          icon={<Wallet size={44} color={color.ok} weight="light" />}
          title="No pending payments"
          body={q || fromDate || toDate ? "No records match the current search or date filter." : "Everyone is paid up."}
        />
      )}
    </>
  );
}

function CollectedTab({
  propertyId,
  search,
  fromDate,
  toDate,
}: {
  propertyId: string;
  search: string;
  fromDate: string;
  toDate: string;
}) {
  const COL = useCols();
  const h = usePaged<Hist>(`/payments/history?property_id=${propertyId}&paged=true&page_size=50`);
  const role = useSession().me?.role?.name;
  const [undoing, setUndoing] = useState<Hist | null>(null);
  const living = useData<Res[]>(`/residents?status=ACTIVE&property_id=${propertyId}`, fetchAll);
  const leaving = useData<Res[]>(`/residents?status=NOTICE_PERIOD&property_id=${propertyId}`, fetchAll);
  const out = useData<Res[]>(`/residents?status=CHECKED_OUT&property_id=${propertyId}`, fetchAll);
  const findRes = buildResidentLookup([...(living.data ?? []), ...(leaving.data ?? []), ...(out.data ?? [])]);
  const [modeFilter, setModeFilter] = useState("ALL");
  const [error, setError] = useState<string | null>(null);

  const q = search.trim().toLowerCase();
  // Strictly collected / settled payments only — never mix pending or unverified UPI/Cash here.
  const rows = h.items
    .filter((p) => {
      const st = (p.status ?? "").toUpperCase();
      return st === "SUCCESS" || st === "PAID";
    })
    .filter((p) => modeFilter === "ALL" || (p.payment_mode ?? "").toUpperCase() === modeFilter)
    .filter((p) => inDateRange(p.paid_at ?? p.created_at, fromDate, toDate))
    .filter((p) => {
      if (!q) return true;
      const res = findRes(p.resident_id, p.resident_name);
      const ref = p.bank_reference || p.utr_number || p.transaction_ref || p.receipt_number || p.invoice_number || "";
      return (
        (p.resident_name ?? "").toLowerCase().includes(q) ||
        (p.room_number ?? res?.room_number ?? "").toLowerCase().includes(q) ||
        ref.toLowerCase().includes(q)
      );
    })
    .sort((a, b) => String(b.paid_at ?? b.created_at ?? "").localeCompare(String(a.paid_at ?? a.created_at ?? "")));

  const receipt = (p: Hist) =>
    downloadProtected(`/receipts/${p.receipt_id}/pdf`, `${p.receipt_number ?? "receipt"}.pdf`, "application/pdf").catch((e) => setError((e as Error).message));

  const headerCell = (label: string, width: number, align: "left" | "right" | "center" = "left", grow = false) => (
    <Text style={[type.small, grow ? { flex: 1, minWidth: width } : { width }, { color: color.ink3, fontWeight: "700", textAlign: align }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{label}</Text>
  );

  return (
    <>
      <Segmented value={modeFilter} onChange={setModeFilter} options={[{ value: "ALL", label: "All" }, { value: "UPI", label: "UPI" }, { value: "CASH", label: "Cash" }]} />
      <View style={{ height: space(3) }} />
      {error ? <ErrorBox message={error} /> : null}
      {undoing ? (
        <UndoPanel key={undoing.id} role={role} startOpen onClose={() => setUndoing(null)} action="Undo this payment"
          title={`Undo ${rupees(undoing.amount)} from ${undoing.resident_name ?? "this resident"}?`}
          body="Use this only for a payment recorded by mistake. The bill becomes owed again and the reference can be used again. It stays in the activity log."
          onUndo={async (reason) => { await api(`/payments/${undoing.id}/undo`, { method: "POST", json: { reason } }); toast("Payment undone. The bill is owed again."); h.reload(); }} />
      ) : null}
      {h.loading ? <LoadingCards /> : h.error && !h.isEmptyError ? <ErrorBox message={h.error} onRetry={h.reload} /> : rows.length ? (
        <Card style={{ paddingVertical: space(2), paddingHorizontal: 0 }}>
          <ScrollView horizontal showsHorizontalScrollIndicator contentContainerStyle={{ paddingHorizontal: space(3.5), flexGrow: 1 }}>
            <View style={{ flexGrow: 1 }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.line }}>
                {headerCell("Resident", COL.resident, "left", true)}
                {headerCell("Room No.", COL.room, "center")}
                {headerCell("Month", COL.month, "center")}
                {headerCell("Monthly Rent", COL.rent, "right")}
                {headerCell("Paid", COL.paid, "right")}
                {headerCell("Payment Mode", COL.mode, "center")}
                {headerCell("Receipt", COL.receipt, "right")}
              </View>
              {rows.map((p, idx) => {
                const res = findRes(p.resident_id, p.resident_name);
                const ref = p.bank_reference || p.utr_number || p.transaction_ref;
                return (
                  <View key={p.id} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
                    <View style={{ flex: 1, minWidth: COL.resident }}>
                      <Text style={[type.label, { color: color.ink }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{p.resident_name ?? "Resident"}</Text>
                      <Text style={[type.small, { color: color.ink3, fontSize: 12 }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>
                        {fmtDateDMY(p.paid_at ?? p.created_at)}{ref ? ` · ${ref}` : ""}
                      </Text>
                    </View>
                    <Text style={[type.small, { width: COL.room, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{p.room_number || res?.room_number || "-"}</Text>
                    <Text style={[type.small, { width: COL.month, color: color.ink2, textAlign: "center" }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{shortMonth(p.billing_month || datePart(p.paid_at ?? p.created_at))}</Text>
                    <Text style={[type.small, { width: COL.rent, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{res?.monthly_rent !== undefined ? rupees(res.monthly_rent) : "-"}</Text>
                    <Text style={[type.small, { width: COL.paid, color: color.ok, fontWeight: "700", textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{rupees(p.amount)}</Text>
                    <View style={{ width: COL.mode, alignItems: "center" }}>
                      <View><Badge label={nice(p.payment_mode) || "-"} tone={statusTone(p.status)} /></View>
                    </View>
                    <View style={{ width: COL.receipt, alignItems: "center", justifyContent: "flex-end", flexDirection: "row", gap: space(3) }}>
                      {role === "SUPER_ADMIN" ? (
                        <Pressable onPress={() => setUndoing(p)} hitSlop={10} accessibilityRole="button" accessibilityLabel={`Undo payment from ${p.resident_name ?? "resident"}`}>
                          <ArrowCounterClockwise size={18} color={color.ink3} />
                        </Pressable>
                      ) : null}
                      {p.receipt_id ? (
                        <Pressable onPress={() => receipt(p)} hitSlop={10} accessibilityLabel="Download receipt PDF">
                          <FilePdf size={20} color={color.ink} />
                        </Pressable>
                      ) : <Text style={[type.small, { color: color.ink3 }]}>-</Text>}
                    </View>
                  </View>
                );
              })}
            </View>
          </ScrollView>
          {h.moreError ? <View style={{ padding: space(3) }}><ErrorBox message={h.moreError} onRetry={h.loadMore} /></View> : null}
          {h.hasMore ? <View style={{ padding: space(3) }}><Button title={`Show older payments (${h.items.length} of ${h.total})`} variant="secondary" onPress={h.loadMore} loading={h.loadingMore} /></View> : null}
        </Card>
      ) : h.hasMore ? (
        <Button title="Show older payments" variant="secondary" onPress={h.loadMore} loading={h.loadingMore} />
      ) : (
        <Empty
          icon={<Receipt size={36} color={color.ink} weight="light" />}
          title="No collected payments"
          body={q || fromDate || toDate || modeFilter !== "ALL" ? "No collected payments match the selected filters." : "Confirmed cash and verified UPI payments appear here."}
        />
      )}
    </>
  );
}

function ConfirmCash({
  propertyId,
  search,
  fromDate,
  toDate,
  onUpdated,
}: {
  propertyId: string;
  search: string;
  fromDate: string;
  toDate: string;
  onUpdated?: () => void;
}) {
  const { data, error, isEmptyError, loading, reload } = useData<{ items: PendingPayment[] }>(`/payments?property_id=${propertyId}&page_size=100`);
  const [open, setOpen] = useState<string | null>(null);
  const [notes, setNotes] = useState("");
  const [utr, setUtr] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const q = search.trim().toLowerCase();
  const all = listOf<PendingPayment>(data as never);
  const toConfirm = all
    .filter(needsCheck)
    .filter((p) => inDateRange(p.created_at, fromDate, toDate))
    .filter((p) => {
      if (!q) return true;
      return (
        (p.resident_name ?? "").toLowerCase().includes(q) ||
        (p.room_number ?? "").toLowerCase().includes(q) ||
        (p.invoice_number ?? "").toLowerCase().includes(q) ||
        (p.payment_number ?? "").toLowerCase().includes(q)
      );
    });

  async function confirm(p: PendingPayment) {
    const cash = isCashPay(p);
    const problem = cash ? null : utrProblem(utr);
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr(null);
    try {
      if (cash) await api(`/payments/cash/${p.id}/confirm`, { method: "POST", json: { notes: notes.trim() || undefined } });
      else await api(`/payments/upi/${p.id}/admin-settle`, { method: "POST", json: { bank_reference: utr.trim(), notes: notes.trim() || undefined } });
      setOpen(null); setNotes(""); setUtr(""); toast(cash ? "Cash payment confirmed" : "UPI payment confirmed"); reload(); onUpdated?.();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function reject(p: PendingPayment) {
    setBusy(true); setErr(null);
    try {
      if (isCashPay(p)) await api(`/payments/cash/${p.id}/reject`, { method: "POST", json: { notes: notes.trim() || "Cash payment not received" } });
      else await api(`/payments/upi/${p.id}/reconcile`, { method: "POST", json: { action: "REJECT", notes: notes.trim() || "Not received in the bank" } });
      setOpen(null); setNotes(""); setUtr(""); toast("Payment rejected", "info"); reload(); onUpdated?.();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  if (loading) return <LoadingCards n={2} />;
  if (error && !isEmptyError) return <ErrorBox message={error} onRetry={reload} />;
  if (!toConfirm.length) return <Empty icon={<CheckCircle size={36} color={color.ok} weight="light" />} title="Nothing to confirm" body="When a resident says they've paid by UPI or cash, it appears here." />;

  return (
    <View style={{ gap: space(3) }}>
      {toConfirm.map((p) => (
        <Card key={p.id} style={{ gap: space(3) }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
            <Text style={{ fontSize: 26, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(p.amount)}</Text>
            <Badge label={isCashPay(p) ? "Cash · check it" : "UPI · check your bank"} tone="warn" />
          </View>
          <Body>{[p.resident_name ?? "Resident", p.room_number ? `Room ${p.room_number}` : null, p.billing_month ? `rent for ${shortMonth(p.billing_month)}` : null].filter(Boolean).join(", ")}</Body>
          <Body muted>{[fmtDateDMY(p.created_at), p.resident_reference ? `Reference they gave: ${p.resident_reference}` : null, p.notes].filter(Boolean).join(", ")}</Body>
          {open === p.id ? (
            <>
              {isCashPay(p) ? null : (
                <Field label="UPI reference (UTR) from your bank app" value={utr} onChangeText={(t) => { setUtr(t); setErr(null); }}
                  keyboardType="number-pad" placeholder="12-digit number" hint="Find this payment in your bank app and copy its UTR." />
              )}
              <Field label="Note (optional)" value={notes} onChangeText={setNotes} placeholder={isCashPay(p) ? "e.g. Received in hand" : "e.g. Seen in the bank on 3 Jan"} />
              {err ? <ErrorBox message={err} /> : null}
              <Button title={isCashPay(p) ? "Confirm cash received" : "Confirm, money is in my bank"} onPress={() => confirm(p)} loading={busy} />
              <Button title="Not received, reject" variant="danger" onPress={() => reject(p)} disabled={busy} />
              <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} disabled={busy} />
            </>
          ) : <Button title={isCashPay(p) ? "Review cash payment" : "Check and confirm"} variant="secondary" onPress={() => { setOpen(p.id); setNotes(""); setUtr(p.resident_reference ?? ""); setErr(null); }} />}
        </Card>
      ))}
    </View>
  );
}

export default function PaymentsTab() {
  const { mode } = useTheme();
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  type Tab = "dues" | "history" | "confirm";
  const params = useLocalSearchParams<{ tab?: Tab }>();
  const valid = (t?: string): t is Tab => !!t && ["dues", "history", "confirm"].includes(t);
  const [tab, setTab] = useState<Tab>(valid(params.tab) ? params.tab : "dues");
  const [seenParam, setSeenParam] = useState(params.tab);
  if (params.tab !== seenParam) { setSeenParam(params.tab); if (valid(params.tab)) setTab(params.tab); }
  const [search, setSearch] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [key, setKey] = useState(0);
  const wide = useWide();
  const ov = useData<OverviewData>("/reports/homes");

  const reloadOv = ov.reload;
  useFocusEffect(useCallback(() => { reloadProps(); setKey((k) => k + 1); reloadOv(); }, [reloadProps, reloadOv]));

  const activeHome = current ? ov.data?.homes?.find((h) => h.id === current) : null;
  const collected = activeHome ? activeHome.collected_this_month : ov.data?.totals?.collected_this_month ?? 0;
  const pending = activeHome ? activeHome.rent_due : ov.data?.totals?.rent_due ?? 0;
  const billed = collected + pending;
  const pct = billed > 0 ? Math.round((collected / billed) * 100) : 0;

  // Softer, lighter green summary card specific to Payments (keeps global brandBlack untouched elsewhere).
  const isDark = mode === "dark";
  const summaryStyle = {
    bg: isDark ? "#1a3327" : "#e7f4ec",
    border: isDark ? "#2d5742" : "#bfdccc",
    divider: isDark ? "#2d5742" : "#c7e1d2",
    value: isDark ? "#ecf7f0" : "#163829",
    label: isDark ? "#b4d6c2" : "#3a614c",
    dueTone: pending > 0 ? (isDark ? "#ff9e96" : color.bad) : (isDark ? "#ecf7f0" : "#163829"),
  };

  const summaryItems = [
    { label: "Collected this month", value: rupees(collected), tone: summaryStyle.value },
    { label: "Still due", value: rupees(pending), tone: summaryStyle.dueTone },
    ...(wide ? [{ label: "Of this month's rent collected", value: `${pct}%`, tone: summaryStyle.value }] : []),
  ];

  return (
    <Screen onRefresh={() => { reloadProps(); setKey((k) => k + 1); ov.reload(); }} refreshing={ov.refreshing}>
      <Header back={false} title="Payments" sub={props.length > 1 ? undefined : currentProp?.name} />
      <PropertyPicker props={props} value={current} onChange={setCurrent} variant="drawer" placeholder="Select PG" />

      {propsLoading ? <LoadingCards /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to track rent dues, collections, and UPI payments." />
      ) : (
        <>
          <View
            style={{
              flexDirection: "row",
              backgroundColor: summaryStyle.bg,
              borderRadius: radius.lg,
              borderWidth: 1,
              borderColor: summaryStyle.border,
              paddingVertical: space(4),
              marginBottom: space(4),
            }}
          >
            {summaryItems.map((it, i) => (
              <View key={it.label} style={{ flex: 1, paddingHorizontal: space(wide ? 5 : 3.5), borderLeftWidth: i ? 1 : 0, borderLeftColor: summaryStyle.divider }}>
                <Text style={{ fontSize: wide ? 24 : 20, lineHeight: wide ? 30 : 26, fontWeight: "700", letterSpacing: -0.5, color: it.tone, fontVariant: ["tabular-nums"] }} numberOfLines={1} adjustsFontSizeToFit>
                  {it.value}
                </Text>
                <Text style={[type.small, { color: summaryStyle.label }]}>{it.label}</Text>
              </View>
            ))}
          </View>

          {/* Search bar & calendar date filter */}
          <View style={{ gap: space(2.5), marginBottom: space(3) }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(3.5), minHeight: 44, maxWidth: wide ? 460 : undefined }}>
              <MagnifyingGlass size={18} color={color.ink3} />
              <TextInput
                value={search}
                onChangeText={setSearch}
                placeholder="Search resident, room no., or reference"
                placeholderTextColor={color.ink3}
                accessibilityLabel="Search payments"
                style={{ flex: 1, fontSize: 15, color: color.ink }}
              />
              {search ? (
                <Pressable onPress={() => setSearch("")} hitSlop={8} accessibilityLabel="Clear search">
                  <X size={16} color={color.ink3} weight="bold" />
                </Pressable>
              ) : null}
            </View>
            <View style={{ flexDirection: "row", gap: space(2), maxWidth: wide ? 460 : undefined }}>
              <View style={{ flex: 1 }}>
                <DatePickerField label="" value={fromDate} onChange={setFromDate} placeholder="From date" allowClear compact maxDate={toDate || undefined} />
              </View>
              <View style={{ flex: 1 }}>
                <DatePickerField label="" value={toDate} onChange={setToDate} placeholder="To date" allowClear compact minDate={fromDate || undefined} />
              </View>
            </View>
          </View>

          <Segmented value={tab} onChange={setTab} options={[{ value: "dues", label: "Unpaid" }, { value: "history", label: "Collected" }, { value: "confirm", label: "Confirm" }]} />
          <View style={{ height: space(4) }} key={`spacer-${key}`} />
          {tab === "dues" ? (
            <PendingTab key={key} propertyId={current} search={search} fromDate={fromDate} toDate={toDate} onUpdated={reloadOv} />
          ) : tab === "history" ? (
            <CollectedTab key={key} propertyId={current} search={search} fromDate={fromDate} toDate={toDate} />
          ) : (
            <ConfirmCash key={key} propertyId={current} search={search} fromDate={fromDate} toDate={toDate} onUpdated={reloadOv} />
          )}
        </>
      )}
    </Screen>
  );
}
