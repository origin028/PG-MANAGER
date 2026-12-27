import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { CheckCircle, FilePdf } from "phosphor-react-native";
import { toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, LoadingCards, Screen, pretty, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { downloadProtected } from "@/lib/download";
import { fmtDate } from "@/lib/dates";
import { listOf, useProperties } from "@/lib/owner";
import { PropertyPicker, Header, NoPropertyState } from "@/components/kit";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Payment = {
  id: string;
  payment_number?: string;
  amount: number;
  status: string;
  payment_mode?: string;
  resident_name?: string;
  room_number?: string | null;
  invoice_number?: string;
  billing_month?: string;
  notes?: string | null;
  receipt_id?: string | null;
  receipt_number?: string | null;
  created_at?: string;
  is_settled?: boolean;
  reported_paid?: boolean;
  resident_reference?: string | null;
};

const isCash = (p: Payment) => (p.payment_mode ?? "").toUpperCase() === "CASH";
const waiting = (p: Payment) => !p.is_settled && (p.status ?? "").toUpperCase() === "PENDING_VERIFICATION";
/** A UPI reference (UTR) is the 12-digit number the bank app shows; spaces are ignored. */
const utrProblem = (s: string) => {
  const ref = s.replace(/\s+/g, "");
  if (!ref) return "Enter the UPI reference (UTR) from your bank app.";
  if (/^\d+$/.test(ref) && ref.length !== 12) return `A UTR has 12 digits. This one has ${ref.length}.`;
  return null;
};

/** The owner checks their bank or cash in hand, then confirms or rejects what residents said they paid.
 * UPI does not confirm itself: nothing reads the bank, so every UPI payment waits here. */
export default function Payments() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const { data, error, isEmptyError, loading, refreshing, reload } = useData<{ items: Payment[] }>(current ? `/payments?property_id=${current}&page_size=100` : null);
  const [open, setOpen] = useState<string | null>(null);
  const [notes, setNotes] = useState("");
  const [utr, setUtr] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const all = listOf<Payment>(data as never);
  const toConfirm = all.filter((p) => waiting(p) && (isCash(p) || p.reported_paid));
  const started = all.filter((p) => waiting(p) && !isCash(p) && !p.reported_paid);
  const recent = all.filter((p) => !waiting(p)).slice(0, 15);

  const done = (msg: string, tone?: "info") => { setOpen(null); setNotes(""); setUtr(""); toast(msg, tone); reload(); };
  async function run(fn: () => Promise<unknown>, msg: string, tone?: "info") {
    setBusy(true); setErr(null);
    try { await fn(); done(msg, tone); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  const confirm = (p: Payment) => {
    if (isCash(p)) return run(() => api(`/payments/cash/${p.id}/confirm`, { method: "POST", json: { notes: notes.trim() || undefined } }), "Cash confirmed and receipt issued");
    const problem = utrProblem(utr);
    if (problem) { setErr(problem); return; }
    return run(() => api(`/payments/upi/${p.id}/admin-settle`, { method: "POST", json: { bank_reference: utr.trim(), notes: notes.trim() || undefined } }), "UPI payment confirmed and receipt issued");
  };
  const reject = (p: Payment) => isCash(p)
    ? run(() => api(`/payments/cash/${p.id}/reject`, { method: "POST", json: { notes: notes.trim() || "Cash payment not received" } }), "Cash payment rejected", "info")
    : run(() => api(`/payments/upi/${p.id}/reconcile`, { method: "POST", json: { action: "REJECT", notes: notes.trim() || "Not received in the bank" } }), "UPI payment rejected", "info");
  const review = (p: Payment) => { setOpen(p.id); setNotes(""); setUtr(p.resident_reference ?? ""); setErr(null); };

  // A plain render function, not a component: a component made here would remount on every keystroke.
  const card = (p: Payment, quiet?: boolean) => {
    const cash = isCash(p);
    return (
      <Card key={p.id} style={{ gap: space(3) }}>
        <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
          <Text style={{ fontSize: 26, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(p.amount)}</Text>
          <Badge label={cash ? "Cash · check it" : quiet ? "UPI · not reported" : "UPI · check your bank"} tone={quiet ? "neutral" : "warn"} />
        </View>
        <Body>{[p.resident_name ?? "Resident", p.room_number ? `Room ${p.room_number}` : null, p.billing_month ? `rent for ${p.billing_month}` : null].filter(Boolean).join(", ")}</Body>
        <Body muted>{[fmtDate(p.created_at), p.resident_reference ? `Reference they gave: ${p.resident_reference}` : null, p.notes].filter(Boolean).join(", ")}</Body>
        {open === p.id ? (
          <>
            {cash ? null : (
              <Field label="UPI reference (UTR) from your bank app" value={utr} onChangeText={(t) => { setUtr(t); setErr(null); }}
                keyboardType="number-pad" placeholder="12-digit number" hint="Find this payment in your bank app and copy its UTR. One UTR can confirm only one payment." />
            )}
            <Field label="Note (optional)" value={notes} onChangeText={setNotes} placeholder={cash ? "e.g. Received in hand" : "e.g. Seen in HDFC on 3 Jan"} />
            {err ? <ErrorBox message={err} /> : null}
            <Button title={cash ? "Confirm cash received" : "Confirm, money is in my bank"} onPress={() => confirm(p)} loading={busy} />
            <Button title="Not received, reject" variant="danger" onPress={() => reject(p)} disabled={busy} />
            <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} disabled={busy} />
          </>
        ) : <Button title={cash ? "Review cash payment" : "Check and confirm"} variant="secondary" onPress={() => review(p)} />}
      </Card>
    );
  };

  return (
    <Screen onRefresh={() => { reloadProps(); reload(); }} refreshing={refreshing}>
      <Header title="Confirm payments" sub="Residents' UPI and cash payments wait here until you check your bank or cash in hand. Nothing confirms itself." />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {propsLoading || (loading && current) ? <LoadingCards n={2} /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add a PG first to confirm payments from residents." />
      ) : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : (
        <>
          {toConfirm.length ? (
            <View style={{ gap: space(3) }}>
              {toConfirm.map((p) => card(p))}
            </View>
          ) : <Empty icon={<CheckCircle size={44} color={color.ok} weight="light" />} title="Nothing to confirm" body="When a resident says they've paid by UPI or cash, it appears here." />}
          {started.length ? (
            <>
              <Text style={[type.h2, { color: color.ink, marginTop: space(6), marginBottom: space(1) }]}>Started, not reported</Text>
              <Body muted style={{ marginBottom: space(2.5) }}>These residents opened their UPI app but didn't say they paid. Confirm one only if you see the money in your bank.</Body>
              <View style={{ gap: space(3) }}>
                {started.map((p) => card(p, true))}
              </View>
            </>
          ) : null}
          {recent.length ? (
            <>
              <Text style={[type.h2, { color: color.ink, marginTop: space(6), marginBottom: space(2.5) }]}>Recent payments</Text>
              <Card style={{ paddingVertical: space(1) }}>
                {recent.map((p, i) => (
                  <View key={p.id} style={{ flexDirection: "row", alignItems: "center", paddingVertical: space(3), gap: space(3), borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
                    <View style={{ flex: 1 }}>
                      <Text style={[type.label, { color: color.ink }]}>{rupees(p.amount)} · {isCash(p) ? "Cash" : pretty(p.payment_mode ?? "UPI")}</Text>
                      <Body muted>
                        {[p.resident_name, fmtDate(p.created_at), p.receipt_number].filter(Boolean).join(", ")}
                      </Body>
                    </View>
                    <Badge label={pretty(p.status)} tone={statusTone(p.status)} />
                    {p.receipt_id ? (
                      <Pressable
                        onPress={() => downloadProtected(`/receipts/${p.receipt_id}/pdf`, `${p.receipt_number ?? "receipt"}.pdf`, "application/pdf").catch((e) => toast((e as Error).message, "error"))}
                        hitSlop={10}
                        accessibilityRole="button"
                        accessibilityLabel="Download receipt PDF"
                      >
                        <FilePdf size={22} color={color.ink} />
                      </Pressable>
                    ) : null}
                  </View>
                ))}
              </Card>
            </>
          ) : null}
        </>
      )}
    </Screen>
  );
}
