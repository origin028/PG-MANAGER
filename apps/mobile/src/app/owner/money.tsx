import { useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { CheckCircle, FilePdf, MagnifyingGlass, Phone, Plus, Receipt, Wallet, WhatsappLogo } from "phosphor-react-native";
import { PropertyPicker, Header, ListRow, NoPropertyState, SmallButton, money, nice } from "@/components/kit";
import { Reveal, toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, LoadingCards, Screen, Segmented, StatStrip, pretty, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { downloadProtected } from "@/lib/download";
import { fmtDate, localToday, monthName } from "@/lib/dates";
import { newFormKey } from "@/lib/form-key";
import { useWide } from "@/lib/layout";
import { fx } from "@/lib/fx";
import { listOf, useProperties } from "@/lib/owner";
import { callPhone, openWhatsapp, telUrl, whatsappUrl } from "@/lib/phone";
import { color, radius, rupees, space, type } from "@/lib/theme";
import { upiAppLabel } from "@/lib/upi";
import { fetchAll, useData, usePaged } from "@/lib/use-data";

type OverviewData = {
  homes: { id: string; name: string; collected_this_month: number; rent_due: number }[];
  totals: { collected_this_month: number; rent_due: number };
};
type Invoice = { id: string; invoice_number: string; billing_month: string; invoice_type: string; amount: number; paid_amount: number; due_date: string; status: string; resident_id: string; resident_name?: string; room_number?: string };
type Res = { id: string; full_name: string; room_number?: string; phone?: string };
type Hist = { id: string; resident_name?: string; invoice_number?: string; billing_month?: string; amount: number; payment_mode: string; status: string; paid_at?: string; created_at: string; receipt_id?: string | null; receipt_number?: string | null };
type PendingPayment = {
  id: string;
  payment_number?: string;
  amount: number;
  status: string;
  payment_mode?: string;
  resident_name?: string;
  invoice_number?: string;
  transaction_ref?: string;
  client_upi_txn_id?: string | null;
  app_package?: string | null;
  created_at?: string;
  is_settled?: boolean;
};

const OPEN = ["PENDING", "PARTIALLY_PAID", "OVERDUE"];
const DONE_STATUSES = ["SUCCESS", "SETTLED", "PAID", "COMPLETED", "FAILED", "CANCELLED", "REFUNDED"];
const today = localToday;

/** A polite, pre-filled rent reminder to send the resident on WhatsApp. */
const reminder = (name: string, amount: number, due: string, month: string) =>
  `Hi ${name.split(" ")[0]}, a friendly reminder that ${rupees(amount)} for ${month} was due on ${fmtDate(due)}. You can pay by UPI from the Smart Group PGs app. Thank you!`;

/** Find a resident by typing their name instead of scrolling a chip list — used by both
 * New bill and Record payment, since both need to pick one resident out of potentially many. */
function ResidentSearchPicker({ residents, value, onChange }: { residents: Res[]; value: string; onChange: (id: string) => void }) {
  const [q, setQ] = useState("");
  const picked = residents.find((r) => r.id === value);
  if (picked && !q) {
    return (
      <Pressable onPress={() => onChange("")} style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", height: 50, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, backgroundColor: color.card, paddingHorizontal: space(4) }}>
        <Text style={[type.body, { color: color.ink, flex: 1, marginRight: space(2) }]} numberOfLines={1}>{picked.full_name}{picked.room_number ? `, room ${picked.room_number}` : ""}</Text>
        <Text style={[type.small, { color: color.ink3, fontWeight: "600" }]}>Change</Text>
      </Pressable>
    );
  }
  const t = q.trim().toLowerCase();
  const matches = t ? residents.filter((r) => r.full_name.toLowerCase().includes(t) || (r.room_number ?? "").toLowerCase().includes(t)) : residents;
  return (
    <View style={{ gap: space(2) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), height: 50 }}>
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

function Dues({ propertyId, onUpdated }: { propertyId: string; onUpdated?: () => void }) {
  const inv = useData<Invoice[]>(`/invoices?property_id=${propertyId}`);
  // Anyone still living here can owe rent, including people who have given notice.
  const living = useData<Res[]>(`/residents?status=ACTIVE&property_id=${propertyId}`, fetchAll);
  const leaving = useData<Res[]>(`/residents?status=NOTICE_PERIOD&property_id=${propertyId}`, fetchAll);
  const residents = [...(living.data ?? []), ...(leaving.data ?? [])];
  const residentsError = living.error ?? leaving.error;
  const [open, setOpen] = useState<string | null>(null);
  const [pay, setPay] = useState({ amount: "", mode: "CASH", ref: "", key: "" });
  const [bill, setBill] = useState<null | { resident: string; type: string; amount: string; due: string; notes: string; key: string }>(null);
  const [recordFor, setRecordFor] = useState<null | string>(null); // "" once searching, a resident id once picked
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wide = useWide();
  const phoneOf = new Map(residents.map((r) => [r.id, r.phone ?? ""]));

  const dues = (inv.data ?? []).filter((i) => OPEN.includes(i.status)).sort((a, b) => a.due_date.localeCompare(b.due_date));
  const total = dues.reduce((s, i) => s + (i.amount - i.paid_amount), 0);

  async function collect(i: Invoice): Promise<boolean> {
    setBusy(true); setError(null);
    try {
      const r = await api<{ receipt_number: string; remaining_balance: number }>("/payments/collect", {
        method: "POST", json: { resident_id: i.resident_id, invoice_id: i.id, property_id: propertyId, collect_amount: Number(pay.amount).toFixed(2), payment_mode: pay.mode, transaction_reference: pay.ref.trim() || null, idempotency_key: pay.key },
      });
      setOpen(null); toast(`Payment saved, receipt ${r.receipt_number}${r.remaining_balance > 0 ? `. ${rupees(r.remaining_balance)} still due` : ""}`); inv.reload(); onUpdated?.();
      return true;
    } catch (e) { setError((e as Error).message); return false; } finally { setBusy(false); }
  }
  async function createBill() {
    if (!bill) return;
    setBusy(true); setError(null);
    try {
      await api("/invoices", { method: "POST", json: { property_id: propertyId, resident_id: bill.resident, invoice_type: bill.type, amount: Number(bill.amount), due_date: bill.due, billing_month: bill.due.slice(0, 7), notes: bill.notes.trim() || null, idempotency_key: bill.key } });
      setBill(null); toast("Bill created. The resident sees it in their app."); inv.reload(); onUpdated?.();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <>
      <View style={{ flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", marginBottom: space(3), gap: space(2) }}>
        <Body style={{ fontWeight: "600" }}>{dues.length} unpaid {dues.length === 1 ? "bill" : "bills"}, {rupees(total)}</Body>
        <View style={{ flexDirection: "row", gap: space(2) }}>
          <SmallButton label="Record payment" tone="light" icon={<Wallet size={16} color={color.ink} />} onPress={() => { setBill(null); setRecordFor(""); }} />
          <SmallButton label="New bill" tone="light" icon={<Plus size={16} color={color.ink} />} onPress={() => { setRecordFor(null); setBill({ resident: "", type: "ELECTRICITY", amount: "", due: today(), notes: "", key: newFormKey() }); }} />
        </View>
      </View>
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}
      {(bill || recordFor !== null) && residentsError ? <View style={{ marginBottom: space(3) }}><ErrorBox message={residentsError} onRetry={() => { living.reload(); leaving.reload(); }} /></View> : null}
      {bill ? (
        <Card style={{ marginBottom: space(3) }}>
          <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Resident</Text>
          <ResidentSearchPicker residents={residents} value={bill.resident} onChange={(id) => setBill({ ...bill, resident: id })} />
          <View style={{ height: space(3) }} />
          <Segmented value={bill.type} onChange={(v) => setBill({ ...bill, type: v })} options={["RENT", "MAINTENANCE", "ELECTRICITY", "PENALTY"].map((t) => ({ value: t, label: nice(t) }))} />
          <View style={{ height: space(3) }} />
          <Field label="Amount (₹)" value={bill.amount} onChangeText={(t) => setBill({ ...bill, amount: money(t) })} keyboardType="decimal-pad" />
          <Field label="Due date" value={bill.due} onChangeText={(t) => setBill({ ...bill, due: t })} placeholder="YYYY-MM-DD" />
          <Field label="Note (optional)" value={bill.notes} onChangeText={(t) => setBill({ ...bill, notes: t })} placeholder="December meter reading" />
          <Button title="Create bill" onPress={createBill} loading={busy} disabled={!bill.resident || Number(bill.amount) <= 0 || !/^\d{4}-\d{2}-\d{2}$/.test(bill.due)} />
          <Button title="Cancel" variant="ghost" onPress={() => setBill(null)} />
        </Card>
      ) : null}
      {recordFor !== null ? (
        <Card style={{ marginBottom: space(3), gap: space(3) }}>
          <Text style={[type.label, { color: color.ink }]}>Who paid?</Text>
          <ResidentSearchPicker residents={residents} value={recordFor} onChange={setRecordFor} />
          {recordFor ? (() => {
            const theirDues = dues.filter((i) => i.resident_id === recordFor);
            if (!theirDues.length) {
              const name = residents.find((r) => r.id === recordFor)?.full_name ?? "They";
              return (
                <>
                  <Body muted>{name} has no pending bill to record a payment against.</Body>
                  <Button title="Create a bill for them instead" variant="secondary"
                    onPress={() => { setBill({ resident: recordFor, type: "ELECTRICITY", amount: "", due: today(), notes: "", key: newFormKey() }); setRecordFor(null); }} />
                </>
              );
            }
            return (
              <View style={{ gap: space(2) }}>
                {theirDues.map((i) => {
                  const bal = i.amount - i.paid_amount;
                  return open === i.id ? (
                    <View key={i.id} style={{ gap: space(2) }}>
                      <Body style={{ fontWeight: "600" }}>{nice(i.invoice_type)} for {monthName(i.billing_month)}, {rupees(bal)} due</Body>
                      <Field label="Amount received (₹)" value={pay.amount} onChangeText={(t) => setPay({ ...pay, amount: money(t) })} keyboardType="decimal-pad" />
                      <Segmented value={pay.mode} onChange={(v) => setPay({ ...pay, mode: v })} options={[{ value: "CASH", label: "Cash" }, { value: "UPI", label: "UPI" }, { value: "BANK_TRANSFER", label: "Bank" }]} />
                      {pay.mode !== "CASH" ? <Field label="Reference / UTR" value={pay.ref} onChangeText={(t) => setPay({ ...pay, ref: t })} autoCapitalize="characters" /> : null}
                      <Button title="Save payment" onPress={async () => { if (await collect(i)) setRecordFor(null); }} loading={busy} disabled={Number(pay.amount) <= 0 || Number(pay.amount) > bal || (pay.mode !== "CASH" && pay.ref.trim().length < 4)} />
                      <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} />
                    </View>
                  ) : (
                    <Pressable key={i.id} onPress={() => { setOpen(i.id); setPay({ amount: String(bal), mode: "CASH", ref: "", key: newFormKey() }); setError(null); }}
                      style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.line }}>
                      <Body>{nice(i.invoice_type)} for {monthName(i.billing_month)}</Body>
                      <Text style={[type.label, { color: color.ink }]}>{rupees(bal)}</Text>
                    </Pressable>
                  );
                })}
              </View>
            );
          })() : null}
          <Button title="Close" variant="ghost" onPress={() => setRecordFor(null)} />
        </Card>
      ) : null}
      {inv.loading ? <LoadingCards /> : inv.error && !inv.isEmptyError ? <ErrorBox message={inv.error} onRetry={inv.reload} /> : dues.length ? (
        <Card style={{ paddingVertical: space(1) }}>
          {dues.map((i, idx) => {
            const bal = i.amount - i.paid_amount;
            const phone = phoneOf.get(i.resident_id);
            const text = reminder(i.resident_name ?? "there", bal, i.due_date, monthName(i.billing_month));
            const late = Math.round((Date.parse(today()) - Date.parse(i.due_date.slice(0, 10))) / 86_400_000);
            const iconBtn = { width: 40, height: 40, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, alignItems: "center" as const, justifyContent: "center" as const };
            const actions = open === i.id ? null : (
              <View style={{ flexDirection: "row", gap: space(2), alignItems: "center" }}>
                <View style={{ flex: wide ? undefined : 1 }}><SmallButton label="Record payment" tone="light" onPress={() => { setOpen(i.id); setPay({ amount: String(bal), mode: "CASH", ref: "", key: newFormKey() }); setError(null); }} /></View>
                {whatsappUrl(phone, text) ? (
                  <Pressable {...fx("hover")} onPress={() => openWhatsapp(phone, text, () => toast("Couldn't open WhatsApp", "error"))} accessibilityRole="button" accessibilityLabel={`Send ${i.resident_name ?? "resident"} a WhatsApp reminder`} style={iconBtn}>
                    <WhatsappLogo size={20} color={color.ok} weight="fill" />
                  </Pressable>
                ) : null}
                {telUrl(phone) ? (
                  <Pressable {...fx("hover")} onPress={() => callPhone(phone)} accessibilityRole="button" accessibilityLabel={`Call ${i.resident_name ?? "resident"}`} style={iconBtn}>
                    <Phone size={18} color={color.ink2} />
                  </Pressable>
                ) : null}
              </View>
            );
            return (
              <Reveal key={i.id} index={idx} style={{ paddingVertical: space(3.5), gap: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
                <View style={{ flexDirection: "row", alignItems: wide ? "center" : "flex-start", gap: space(3) }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.label, { color: color.ink, fontSize: 15 }]} numberOfLines={1}>{i.resident_name ?? "Resident"}</Text>
                    <Text style={[type.small, { color: color.ink3 }]}>{i.room_number ? `Room ${i.room_number}, ` : ""}{nice(i.invoice_type).toLowerCase()} for {monthName(i.billing_month)}</Text>
                  </View>
                  <View style={{ alignItems: "flex-end" }}>
                    <Text style={{ fontSize: 17, lineHeight: 22, fontWeight: "700", color: color.ink, fontVariant: ["tabular-nums"] }}>{rupees(bal)}</Text>
                    <Text style={[type.small, { color: late > 0 ? color.bad : color.ink3, fontWeight: late > 0 ? "600" : "400" }]}>{late > 0 ? `${late} day${late === 1 ? "" : "s"} late` : `Due ${fmtDate(i.due_date)}`}</Text>
                  </View>
                  {wide ? <View style={{ minWidth: 244, alignItems: "flex-end" }}>{actions}</View> : null}
                </View>
                {!wide ? actions : null}
                {open === i.id ? (
                  <View>
                    <Field label="Amount received (₹)" value={pay.amount} onChangeText={(t) => setPay({ ...pay, amount: money(t) })} keyboardType="decimal-pad" />
                    <Segmented value={pay.mode} onChange={(v) => setPay({ ...pay, mode: v })} options={[{ value: "CASH", label: "Cash" }, { value: "UPI", label: "UPI" }, { value: "BANK_TRANSFER", label: "Bank" }]} />
                    <View style={{ height: space(3) }} />
                    {pay.mode !== "CASH" ? <Field label="Reference / UTR" value={pay.ref} onChangeText={(t) => setPay({ ...pay, ref: t })} autoCapitalize="characters" /> : null}
                    <View style={{ flexDirection: "row", gap: space(2) }}>
                      <Button title="Save payment" onPress={() => collect(i)} loading={busy} disabled={Number(pay.amount) <= 0 || Number(pay.amount) > bal || (pay.mode !== "CASH" && pay.ref.trim().length < 4)} style={wide ? undefined : { flex: 1 }} />
                      <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} />
                    </View>
                  </View>
                ) : null}
              </Reveal>
            );
          })}
        </Card>
      ) : <Empty icon={<Wallet size={44} color={color.ok} weight="light" />} title="No pending dues" body="Everyone is paid up." />}
    </>
  );
}

function History({ propertyId }: { propertyId?: string | null }) {
  const h = usePaged<Hist>(propertyId ? `/payments/history?property_id=${propertyId}&paged=true&page_size=50` : `/payments/history?paged=true`);
  const [q, setQ] = useState("ALL");
  const [error, setError] = useState<string | null>(null);
  const rows = h.items.filter((p) => q === "ALL" || p.payment_mode === q);
  const receipt = (p: Hist) => downloadProtected(`/receipts/${p.receipt_id}/pdf`, `${p.receipt_number ?? "receipt"}.pdf`, "application/pdf").catch((e) => setError((e as Error).message));
  return (
    <>
      <Segmented value={q} onChange={setQ} options={[{ value: "ALL", label: "All" }, { value: "UPI", label: "UPI" }, { value: "CASH", label: "Cash" }, { value: "BANK_TRANSFER", label: "Bank" }]} />
      <View style={{ height: space(3) }} />
      {error ? <ErrorBox message={error} /> : null}
      {h.loading ? <LoadingCards /> : h.error && !h.isEmptyError ? <ErrorBox message={h.error} onRetry={h.reload} /> : rows.length ? (
        <Card style={{ paddingVertical: space(1) }}>
          {rows.map((p) => (
            <ListRow key={p.id} title={`${rupees(p.amount)} from ${p.resident_name ?? "Resident"}`}
              sub={`${nice(p.payment_mode)}, ${fmtDate(p.paid_at ?? p.created_at)}${p.billing_month ? `, for ${monthName(p.billing_month)}` : ""}`}
              right={
                <View style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
                  <Badge label={nice(p.status)} tone={statusTone(p.status)} />
                  {p.receipt_id ? <Pressable onPress={() => receipt(p)} hitSlop={10} accessibilityLabel="Download receipt"><FilePdf size={22} color={color.ink} /></Pressable> : null}
                </View>} />
          ))}
          {h.moreError ? <ErrorBox message={h.moreError} onRetry={h.loadMore} /> : null}
          {h.hasMore ? <View style={{ paddingVertical: space(3) }}><Button title={`Show older payments (${h.items.length} of ${h.total})`} variant="secondary" onPress={h.loadMore} loading={h.loadingMore} /></View> : null}
        </Card>
      ) : h.hasMore ? <Button title="Show older payments" variant="secondary" onPress={h.loadMore} loading={h.loadingMore} />
        : <Empty icon={<Receipt size={36} color={color.ink} weight="light" />} title="No payments recorded yet" body="Recorded cash, bank, and confirmed UPI payments appear here." />}
    </>
  );
}

function ConfirmUpi({ propertyId, onUpdated }: { propertyId: string; onUpdated?: () => void }) {
  const { data, error, isEmptyError, loading, reload } = useData<{ items: PendingPayment[] }>(`/payments?property_id=${propertyId}&page_size=100`);
  const [open, setOpen] = useState<string | null>(null);
  const [utr, setUtr] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const all = listOf<PendingPayment>(data as never);
  const toConfirm = all.filter((p) => !p.is_settled && !DONE_STATUSES.includes((p.status ?? "").toUpperCase()));

  async function confirm(p: PendingPayment) {
    setBusy(true); setErr(null);
    try {
      await api(`/payments/upi/${p.id}/admin-settle`, { method: "POST", json: { bank_reference: utr.trim(), notes: "Confirmed in owner app" } });
      setOpen(null); setUtr(""); toast("UPI payment confirmed"); reload(); onUpdated?.();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function reject(p: PendingPayment) {
    setBusy(true); setErr(null);
    try {
      await api(`/payments/upi/${p.id}/reconcile`, { method: "POST", json: { action: "REJECT", notes: "Not found in bank credit statement" } });
      setOpen(null); setUtr(""); toast("Payment marked as failed", "info"); reload(); onUpdated?.();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  if (loading) return <LoadingCards n={2} />;
  if (error && !isEmptyError) return <ErrorBox message={error} onRetry={reload} />;
  if (!toConfirm.length) return <Empty icon={<CheckCircle size={36} color={color.ok} weight="light" />} title="All UPI confirmed" body="No pending UPI payments waiting for your verification." />;

  return (
    <View style={{ gap: space(3) }}>
      {toConfirm.map((p) => {
        const appName = upiAppLabel(p.app_package);
        return (
          <Card key={p.id} style={{ gap: space(3) }}>
            <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
              <Text style={{ fontSize: 26, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(p.amount)}</Text>
              <Badge label={pretty(p.status)} tone="warn" />
            </View>
            <Body>{p.resident_name ?? "Resident"}{p.invoice_number ? `, ${p.invoice_number}` : ""}</Body>
            <Body muted>
              {fmtDate(p.created_at)}
              {p.transaction_ref ? `, ref ${p.transaction_ref}` : ""}
              {appName ? `, ${appName}` : ""}
            </Body>
            {p.client_upi_txn_id ? (
              <Body muted style={{ fontSize: 13 }}>Claimed UPI ref: {p.client_upi_txn_id} (verify in bank statement)</Body>
            ) : null}
            {open === p.id ? (
              <>
                <Field label="UTR / bank reference" value={utr} onChangeText={setUtr} autoCapitalize="characters" placeholder="From your bank app" />
                {err ? <ErrorBox message={err} /> : null}
                <Button title="Confirm received" onPress={() => confirm(p)} loading={busy} disabled={utr.trim().length < 4} />
                <Button title="Not received, reject" variant="danger" onPress={() => reject(p)} disabled={busy} />
                <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} disabled={busy} />
              </>
            ) : <Button title="Confirm payment" variant="secondary" onPress={() => { setOpen(p.id); setUtr(""); setErr(null); }} />}
          </Card>
        );
      })}
    </View>
  );
}

export default function PaymentsTab() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  type Tab = "dues" | "history" | "confirm";
  const params = useLocalSearchParams<{ tab?: Tab }>();
  const valid = (t?: string): t is Tab => !!t && ["dues", "history", "confirm"].includes(t);
  const [tab, setTab] = useState<Tab>(valid(params.tab) ? params.tab : "dues");
  const [seenParam, setSeenParam] = useState(params.tab);
  if (params.tab !== seenParam) { setSeenParam(params.tab); if (valid(params.tab)) setTab(params.tab); }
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

  return (
    <Screen onRefresh={() => { reloadProps(); setKey((k) => k + 1); ov.reload(); }} refreshing={ov.refreshing}>
      <Header back={false} title="Payments" sub={props.length > 1 ? undefined : currentProp?.name} />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />

      {propsLoading ? <LoadingCards /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to track rent dues, collections, and UPI payments." />
      ) : (
        <>
          <StatStrip tone="brand" style={{ marginBottom: space(4) }} items={[
            { label: "Collected this month", value: rupees(collected) },
            { label: "Still due", value: rupees(pending), tone: pending > 0 ? "#ffb4ab" : undefined },
            ...(wide ? [{ label: "Of this month's rent collected", value: `${pct}%` }] : []),
          ]} />

          <Segmented value={tab} onChange={setTab} options={[{ value: "dues", label: "Who owes" }, { value: "history", label: "Collected" }, { value: "confirm", label: "Confirm UPI" }]} />
          <View style={{ height: space(4) }} key={`spacer-${key}`} />
          {tab === "dues" ? <Dues key={key} propertyId={current} onUpdated={reloadOv} /> : tab === "history" ? <History key={key} propertyId={current} /> : <ConfirmUpi key={key} propertyId={current} onUpdated={reloadOv} />}
        </>
      )}
    </Screen>
  );
}
