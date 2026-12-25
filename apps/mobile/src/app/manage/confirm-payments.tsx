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
  invoice_number?: string;
  notes?: string | null;
  receipt_id?: string | null;
  receipt_number?: string | null;
  created_at?: string;
  is_settled?: boolean;
};

/** Manual confirmation is exclusively for CASH payments. UPI payments settle automatically after backend verification. */
export default function Payments() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const { data, error, isEmptyError, loading, refreshing, reload } = useData<{ items: Payment[] }>(current ? `/payments?property_id=${current}&page_size=100` : null);
  const [open, setOpen] = useState<string | null>(null);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const all = listOf<Payment>(data as never).filter((p) => (p.payment_mode ?? "").toUpperCase() === "CASH");
  const toConfirm = all.filter((p) => !p.is_settled && (p.status ?? "").toUpperCase() === "PENDING_VERIFICATION");
  const recent = all.filter((p) => !toConfirm.includes(p)).slice(0, 15);

  async function confirm(p: Payment) {
    setBusy(true); setErr(null);
    try {
      await api(`/payments/cash/${p.id}/confirm`, { method: "POST", json: { notes: notes.trim() || undefined } });
      setOpen(null); setNotes(""); toast("Cash payment confirmed and receipt issued"); reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function reject(p: Payment) {
    setBusy(true); setErr(null);
    try {
      await api(`/payments/cash/${p.id}/reject`, { method: "POST", json: { notes: notes.trim() || "Cash payment not received" } });
      setOpen(null); setNotes(""); toast("Cash payment rejected", "info"); reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Screen onRefresh={() => { reloadProps(); reload(); }} refreshing={refreshing}>
      <Header title="Confirm cash payments" sub="Confirm or reject cash payments reported by residents. Verified UPI payments update automatically." />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {propsLoading || (loading && current) ? <LoadingCards n={2} /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add a PG first to confirm cash payments from residents." />
      ) : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : (
        <>
          {toConfirm.length ? (
            <View style={{ gap: space(3) }}>
              {toConfirm.map((p) => (
                <Card key={p.id} style={{ gap: space(3) }}>
                  <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                    <Text style={{ fontSize: 26, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(p.amount)}</Text>
                    <Badge label="Cash · Pending" tone="warn" />
                  </View>
                  <Body>{p.resident_name ?? "Resident"}{p.invoice_number ? `, ${p.invoice_number}` : ""}</Body>
                  <Body muted>{[fmtDate(p.created_at), p.notes].filter(Boolean).join(", ")}</Body>
                  {open === p.id ? (
                    <>
                      <Field label="Note (optional)" value={notes} onChangeText={setNotes} placeholder="e.g. Received in hand" />
                      {err ? <ErrorBox message={err} /> : null}
                      <Button title="Confirm cash received" onPress={() => confirm(p)} loading={busy} />
                      <Button title="Not received, reject" variant="danger" onPress={() => reject(p)} disabled={busy} />
                      <Button title="Cancel" variant="ghost" onPress={() => setOpen(null)} disabled={busy} />
                    </>
                  ) : <Button title="Review cash payment" variant="secondary" onPress={() => { setOpen(p.id); setNotes(""); setErr(null); }} />}
                </Card>
              ))}
            </View>
          ) : <Empty icon={<CheckCircle size={44} color={color.ok} weight="light" />} title="Nothing to confirm" body="Cash payments reported by residents appear here." />}
          {recent.length ? (
            <>
              <Text style={[type.h2, { color: color.ink, marginTop: space(6), marginBottom: space(2.5) }]}>Recent cash payments</Text>
              <Card style={{ paddingVertical: space(1) }}>
                {recent.map((p, i) => (
                  <View key={p.id} style={{ flexDirection: "row", alignItems: "center", paddingVertical: space(3), gap: space(3), borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
                    <View style={{ flex: 1 }}>
                      <Text style={[type.label, { color: color.ink }]}>{rupees(p.amount)}</Text>
                      <Body muted>
                        {[p.resident_name, fmtDate(p.created_at), p.receipt_number].filter(Boolean).join(", ")}
                      </Body>
                    </View>
                    <Badge label={pretty(p.status)} tone={statusTone(p.status)} />
                    {p.receipt_id ? (
                      <Pressable
                        onPress={() => downloadProtected(`/receipts/${p.receipt_id}/pdf`, `${p.receipt_number ?? "receipt"}.pdf`, "application/pdf").catch((e) => toast((e as Error).message, "error"))}
                        hitSlop={10}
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
