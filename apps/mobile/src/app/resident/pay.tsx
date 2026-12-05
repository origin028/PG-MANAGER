import { useEffect, useEffectEvent, useRef, useState } from "react";
import { AppState, Linking, Platform, Pressable, Text, View } from "react-native";
import { CaretRight, CheckCircle, Receipt } from "phosphor-react-native";
import { CountUp, Reveal, Sheet, toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, H2, LoadingCards, Row, Screen, Title, pretty, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, monthName } from "@/lib/dates";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Invoice = { id: string; invoice_number: string; billing_month: string; amount: number; outstanding_balance: number; due_date: string; status: string; can_pay: boolean };
type Payment = {
  id?: string; payment_number?: string; invoice_number?: string; amount: number; status: string; created_at?: string; paid_at?: string;
  payment_mode?: string; transaction_reference?: string; receipt_number?: string | null;
};
/** "INV-202602-..." -> "February 2026" */
const monthOf = (p: Payment) => {
  const m = p.invoice_number?.match(/INV-(\d{4})(\d{2})/);
  return m ? monthName(`${m[1]}-${m[2]}`) : null;
};
type Upi = { payment_id: string; amount: number; payee_vpa: string; payee_name: string; upi_uri: string };

/**
 * Pay rent by UPI (unchanged backend flow): create a payment, open the resident's UPI app with the amount
 * filled in, and when they come back mark it submitted. The owner confirms receipt in their app.
 */
export default function Pay() {
  const inv = useData<Invoice[]>("/resident/invoices");
  const pays = useData<Payment[]>("/resident/payments");
  const [active, setActive] = useState<Upi | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const [receipt, setReceipt] = useState<Payment | null>(null);
  const pending = useRef<Upi | null>(null);

  const onReturnFromUpi = useEffectEvent(async () => {
    const p = pending.current;
    if (!p) return;
    pending.current = null;
    await api(`/payments/upi/${p.payment_id}/return`, { method: "POST", json: {} }).catch(() => {});
    setSubmitted(true);
    inv.reload(); pays.reload();
  });

  // When the resident comes back from the UPI app, tell the backend.
  useEffect(() => {
    const sub = AppState.addEventListener("change", (state) => { if (state === "active") onReturnFromUpi(); });
    return () => sub.remove();
  }, []);

  async function pay(invoice: Invoice) {
    setBusy(invoice.id); setError(null); setSubmitted(false);
    try {
      const upi = await api<Upi>("/payments/upi/initiate", { method: "POST", json: { invoice_id: invoice.id, idempotency_key: `upi-${invoice.id}` } });
      setActive(upi);
      if (Platform.OS !== "web" && (await Linking.canOpenURL(upi.upi_uri))) {
        pending.current = upi;
        await Linking.openURL(upi.upi_uri);
      }
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  }

  async function markPaid() {
    if (!active) return;
    await api(`/payments/upi/${active.payment_id}/return`, { method: "POST", json: {} }).catch(() => {});
    setSubmitted(true); setActive(null); toast("Payment submitted. Your owner will confirm it.");
    inv.reload(); pays.reload();
  }

  const open = (inv.data ?? []).filter((i) => i.can_pay && i.outstanding_balance > 0);

  return (
    <Screen onRefresh={() => { inv.reload(); pays.reload(); }} refreshing={inv.refreshing}>
      <Title sub="Pay by UPI. The owner confirms it, then your receipt appears here.">Rent</Title>
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {submitted ? (
        <Reveal><Card tone="cream" style={{ flexDirection: "row", gap: space(3), alignItems: "center", marginBottom: space(3) }}>
          <CheckCircle size={28} color={color.ok} weight="fill" />
          <Body style={{ flex: 1 }}>Payment submitted. You'll see it as paid once the owner confirms.</Body>
        </Card></Reveal>
      ) : null}

      {active && !submitted ? (
        <Card style={{ gap: space(3), marginBottom: space(3), borderWidth: 1, borderColor: color.ink }}>
          <Text style={[type.h2, { color: color.ink }]}>Pay {rupees(active.amount)}</Text>
          <Body>If your UPI app didn't open, pay this UPI ID from any app:</Body>
          <Row label="UPI ID" value={active.payee_vpa} />
          <Row label="Name" value={active.payee_name} />
          <Button title="I've paid" onPress={markPaid} />
        </Card>
      ) : null}

      {inv.loading ? <LoadingCards n={2} /> : inv.error && !inv.isEmptyError ? <ErrorBox message={inv.error} onRetry={inv.reload} /> : open.length ? (
        <View style={{ gap: space(3) }}>
          {open.map((i, idx) => (
            <Reveal key={i.id} index={idx}>
            <Card style={{ gap: space(3) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>{monthName(i.billing_month)}</Text>
                <Badge label={pretty(i.status)} tone={statusTone(i.status)} />
              </View>
              <CountUp value={i.outstanding_balance} format={rupees} style={{ fontSize: 34, fontWeight: "700", letterSpacing: -1, color: color.ink }} />
              <Body muted>Due {fmtDate(i.due_date)}</Body>
              <Button title="Pay with UPI" onPress={() => pay(i)} loading={busy === i.id} />
            </Card>
            </Reveal>
          ))}
        </View>
      ) : (
        <Empty icon={<CheckCircle size={44} color={color.ok} weight="light" />} title="You're all paid up" body="New rent shows here at the start of each month." />
      )}

      <H2>History</H2>
      {pays.data?.length ? (
        <Card style={{ paddingVertical: space(2) }}>
          {pays.data.slice(0, 12).map((p, idx) => (
            <Pressable key={p.id ?? idx} onPress={() => setReceipt(p)} accessibilityRole="button" accessibilityLabel={`Receipt for ${rupees(p.amount)}`}
              style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3) }}>
              <Receipt size={22} color={color.ink} weight="light" />
              <View style={{ flex: 1 }}>
                <Text style={[type.label, { color: color.ink }]}>{rupees(p.amount)}{monthOf(p) ? <Text style={{ color: color.ink3, fontWeight: "400" }}>{` · ${monthOf(p)}`}</Text> : null}</Text>
                <Body muted>{fmtDate(p.paid_at ?? p.created_at)}</Body>
              </View>
              <Badge label={pretty(p.status)} tone={statusTone(p.status)} />
              <CaretRight size={16} color={color.ink3} />
            </Pressable>
          ))}
        </Card>
      ) : <Body muted>No payments yet.</Body>}

      <Sheet open={!!receipt} onClose={() => setReceipt(null)} title="Payment receipt">
        {receipt ? (
          <View style={{ gap: space(1) }}>
            <Text style={{ fontSize: 34, fontWeight: "700", color: color.ink, letterSpacing: -1 }}>{rupees(receipt.amount)}</Text>
            <View style={{ alignSelf: "flex-start", marginBottom: space(2) }}><Badge label={pretty(receipt.status)} tone={statusTone(receipt.status)} /></View>
            {monthOf(receipt) ? <Row label="Rent for" value={monthOf(receipt)!} /> : null}
            <Row label="Paid on" value={fmtDate(receipt.paid_at ?? receipt.created_at)} />
            <Row label="Method" value={pretty(receipt.payment_mode ?? "UPI")} />
            <Row label="Receipt no." value={receipt.receipt_number ?? receipt.payment_number ?? "-"} />
            {receipt.invoice_number ? <Row label="Bill no." value={receipt.invoice_number} /> : null}
            {receipt.transaction_reference && receipt.transaction_reference !== receipt.payment_number ? <Row label="UPI reference" value={receipt.transaction_reference} /> : null}
          </View>
        ) : null}
      </Sheet>
    </Screen>
  );
}
