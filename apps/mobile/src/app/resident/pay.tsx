import { useEffect, useEffectEvent, useRef, useState } from "react";
import { AppState, Platform, Pressable, Text, View } from "react-native";
import { ArrowSquareOut, CaretRight, CheckCircle, FilePdf, Receipt, ShieldCheck } from "phosphor-react-native";
import { confirmAction } from "@/components/kit";
import { CountUp, Reveal, Sheet, toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, H2, LoadingCards, Row, Screen, Title, pretty, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, monthName } from "@/lib/dates";
import { downloadProtected } from "@/lib/download";
import { color, radius, rupees, space, type } from "@/lib/theme";
import { KNOWN_UPI_APPS, UPI_MERCHANT_CONFIG, discoverInstalledUpiApps, launchDirectUpiIntent, upiAppLabel } from "@/lib/upi";
import { useData } from "@/lib/use-data";
import type { InstalledUpiApp } from "../../../modules/upi-intent";

type Invoice = {
  id: string;
  invoice_number: string;
  billing_month: string;
  invoice_type?: string;
  amount: number;
  paid_amount?: number;
  outstanding_balance: number;
  due_date: string;
  status: string;
  can_pay: boolean;
};

type Payment = {
  id?: string;
  payment_number?: string;
  invoice_number?: string;
  billing_month?: string;
  amount: number;
  status: string;
  reconciliation_status?: string | null;
  created_at?: string;
  paid_at?: string;
  payment_mode?: string;
  transaction_reference?: string;
  transaction_ref?: string | null;
  bank_reference?: string | null;
  receipt_id?: string | null;
  receipt_number?: string | null;
};

type UpiInitiate = {
  payment_id: string;
  payment_number?: string;
  transaction_ref: string;
  amount: number;
  currency: string;
  payee_vpa: string;
  payee_name: string;
  upi_uri: string;
  google_pay_uri?: string;
  phonepe_uri?: string;
  navi_uri?: string | null;
};

type PickerState = {
  invoice: Invoice;
  upi: UpiInitiate;
  nativeModuleAvailable: boolean;
  installedApps: InstalledUpiApp[];
};

/** "INV-202602-..." -> "February 2026" */
const monthOf = (p: Payment) => {
  if (p.billing_month) return monthName(p.billing_month);
  const m = p.invoice_number?.match(/INV-(\d{4})(\d{2})/);
  return m ? monthName(`${m[1]}-${m[2]}`) : null;
};

const newAttemptKey = (invoiceId: string) =>
  `upi-${invoiceId}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/**
 * Direct UPI Intent rent payment screen:
 * - Fetches trusted outstanding balances and transaction refs from the backend
 * - Launches Google Pay, PhonePe, Navi, or Android's generic UPI Intent chooser
 * - Never marks an invoice PAID from a client UPI app response; waits for bank/owner verification
 */
export default function Pay() {
  const inv = useData<Invoice[]>("/resident/invoices");
  const pays = useData<Payment[]>("/resident/payments");
  const [active, setActive] = useState<UpiInitiate | null>(null);
  const [picker, setPicker] = useState<PickerState | null>(null);
  const [pickerError, setPickerError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [launchingApp, setLaunchingApp] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submittedNote, setSubmittedNote] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Payment | null>(null);
  const [receiptBusy, setReceiptBusy] = useState(false);

  const pending = useRef<UpiInitiate | null>(null);
  const attemptKeys = useRef<Record<string, string>>({});

  const onReturnFromUpi = useEffectEvent(async () => {
    const p = pending.current;
    if (!p) return;
    pending.current = null;
    await api(`/payments/upi/${p.payment_id}/return`, { method: "POST", json: {} }).catch(() => {});
    setSubmittedNote("Payment submitted for verification. It stays pending until the owner confirms receipt in their bank account.");
    setActive(null);
    inv.reload();
    pays.reload();
  });

  // Fallback for Linking-based launches (Expo Go): report return to backend when app foregrounds
  useEffect(() => {
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") onReturnFromUpi();
    });
    return () => sub.remove();
  }, []);

  async function startUpiPay(invoice: Invoice) {
    setBusy(invoice.id);
    setError(null);
    setPickerError(null);
    setSubmittedNote(null);

    try {
      const idempotencyKey = attemptKeys.current[invoice.id] ?? newAttemptKey(invoice.id);
      attemptKeys.current[invoice.id] = idempotencyKey;

      const [upi, discovery] = await Promise.all([
        api<UpiInitiate>("/payments/upi/initiate", {
          method: "POST",
          json: { invoice_id: invoice.id, idempotency_key: idempotencyKey },
        }),
        discoverInstalledUpiApps(),
      ]);

      if (Platform.OS === "ios") {
        const res = await launchDirectUpiIntent(upi.upi_uri, null);
        if (res.mode === "linking" && res.launched) {
          pending.current = upi;
          setActive(upi);
        } else {
          setActive(upi);
          if (res.mode === "linking" && res.error) setError(res.error);
        }
      } else {
        // Android and the deployed web build: an overlay sheet to pick the UPI app. (On the web
        // this used to just add a small card at the top of the page, so the button looked dead.)
        setPicker({
          invoice,
          upi,
          nativeModuleAvailable: discovery.nativeModuleAvailable,
          installedApps: discovery.installedApps,
        });
      }
    } catch (e) {
      const message = (e as Error).message;
      setError(message);
      toast(message, "error");
    } finally {
      setBusy(null);
    }
  }

  async function handleChooseUpiApp(packageName: string | null, label: string) {
    if (!picker) return;
    const { invoice, upi } = picker;
    setLaunchingApp(packageName ?? "GENERIC_CHOOSER");
    setPickerError(null);
    setError(null);

    try {
      const res = await launchDirectUpiIntent(upi.upi_uri, packageName, `Pay ${rupees(upi.amount)} via UPI`);

      if (res.mode === "linking") {
        setPicker(null);
        if (res.launched) {
          pending.current = upi;
          setActive(upi);
        } else {
          setActive(upi);
          setError(res.error ?? "No compatible UPI app could be opened. You can pay manually below or cancel.");
        }
        return;
      }

      const outcome = res.outcome;
      const usedPkg = outcome.appPackage ?? packageName ?? undefined;

      if (outcome.status === "NO_UPI_APP") {
        setPicker(null);
        setActive(upi);
        setError("No compatible UPI app (Google Pay, PhonePe, Navi, etc.) is installed on this device.");
        return;
      }

      if (outcome.status === "LAUNCH_ERROR") {
        setPickerError(outcome.message || `Could not open ${label}. Choose another UPI app or try the system chooser.`);
        return;
      }

      setPicker(null);
      delete attemptKeys.current[invoice.id];

      if (outcome.status === "CANCELLED") {
        await api("/payments/upi/response", {
          method: "POST",
          json: {
            payment_id: upi.payment_id,
            status: "CANCELLED",
            txn_ref: outcome.txnRef ?? upi.transaction_ref,
            response_code: outcome.responseCode ?? undefined,
            raw_response: outcome.rawResponse ?? undefined,
            app_package: usedPkg,
          },
        }).catch(() => api(`/payments/upi/${upi.payment_id}/cancel`, { method: "POST", json: {} }).catch(() => {}));
        setActive(null);
        toast("Payment cancelled. Your bill remains unpaid.", "info");
        inv.reload();
        pays.reload();
        return;
      }

      if (outcome.status === "FAILURE") {
        await api("/payments/upi/response", {
          method: "POST",
          json: {
            payment_id: upi.payment_id,
            status: "FAILURE",
            txn_ref: outcome.txnRef ?? upi.transaction_ref,
            upi_txn_id: outcome.upiTxnId ?? undefined,
            approval_ref_no: outcome.approvalRefNo ?? undefined,
            response_code: outcome.responseCode ?? undefined,
            raw_response: outcome.rawResponse ?? undefined,
            app_package: usedPkg,
          },
        }).catch(() => {});
        setActive(null);
        setError(
          `The UPI app reported a failed payment${outcome.responseCode ? ` (code ${outcome.responseCode})` : ""}. Your invoice remains unpaid.`,
        );
        inv.reload();
        pays.reload();
        return;
      }

      // SUCCESS, SUBMITTED, PENDING, or UNKNOWN (incomplete callback):
      // CRITICAL: Keep in PENDING_VERIFICATION; NEVER mark PAID from client response alone.
      await api("/payments/upi/response", {
        method: "POST",
        json: {
          payment_id: upi.payment_id,
          status: outcome.status,
          txn_ref: outcome.txnRef ?? upi.transaction_ref,
          upi_txn_id: outcome.upiTxnId ?? undefined,
          approval_ref_no: outcome.approvalRefNo ?? undefined,
          response_code: outcome.responseCode ?? undefined,
          raw_response: outcome.rawResponse ?? undefined,
          app_package: usedPkg,
        },
      }).catch(() => api(`/payments/upi/${upi.payment_id}/return`, { method: "POST", json: {} }).catch(() => {}));

      setActive(null);
      const refHint = outcome.upiTxnId ?? outcome.approvalRefNo ?? upi.transaction_ref;
      if (outcome.isIncomplete || outcome.status === "UNKNOWN" || outcome.status === "PENDING") {
        setSubmittedNote(
          `Returned from ${upiAppLabel(usedPkg) ?? label} with pending or incomplete status (Ref ${refHint}). Payment stays pending verification until the owner confirms it.`,
        );
      } else {
        setSubmittedNote(
          `Payment submitted via ${upiAppLabel(usedPkg) ?? label} (Ref ${refHint}). It remains pending verification until the owner confirms receipt in their bank account.`,
        );
      }
      toast("Submitted for owner verification");
      inv.reload();
      pays.reload();
    } catch (e) {
      setError((e as Error).message || "Unable to complete UPI request.");
    } finally {
      setLaunchingApp(null);
    }
  }

  async function cancelActiveAttempt(upi: UpiInitiate) {
    attemptKeys.current = {};
    pending.current = null;
    setPicker(null);
    setActive(null);
    setPickerError(null);
    try {
      await api(`/payments/upi/${upi.payment_id}/cancel`, { method: "POST", json: {} });
      toast("Payment attempt cancelled", "info");
    } catch (e) {
      toast((e as Error).message, "error");
    }
    inv.reload();
    pays.reload();
  }

  async function markManualPaid() {
    if (!active) return;
    setBusy("submit"); setError(null);
    try {
      await api(`/payments/upi/${active.payment_id}/return`, { method: "POST", json: {} });
    } catch (e) {
      setError((e as Error).message); // keep the details open so they can submit again
      return;
    } finally {
      setBusy(null);
    }
    pending.current = null;
    setSubmittedNote("Payment submitted for verification. You'll see it as paid once the owner confirms receipt.");
    setActive(null);
    attemptKeys.current = {};
    toast("Payment submitted. Your owner will confirm it.");
    inv.reload();
    pays.reload();
  }

  /** A bill with a payment waiting can't be paid again. If they closed the app without paying, let them restart. */
  async function startAgain(i: Invoice) {
    setBusy(i.id); setError(null);
    try {
      const waitingPayment = await api<UpiInitiate>("/payments/upi/initiate", { method: "POST", json: { invoice_id: i.id, idempotency_key: newAttemptKey(i.id) } });
      await api(`/payments/upi/${waitingPayment.payment_id}/cancel`, { method: "POST", json: {} });
      setSubmittedNote(null);
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); inv.reload(); pays.reload(); }
  }

  async function downloadReceiptPdf(p: Payment) {
    if (!p.receipt_id) return;
    setReceiptBusy(true);
    try {
      await downloadProtected(`/receipts/${p.receipt_id}/pdf`, `${p.receipt_number ?? "receipt"}.pdf`, "application/pdf");
    } catch (e) {
      toast((e as Error).message || "Could not download receipt PDF", "error");
    } finally {
      setReceiptBusy(false);
    }
  }

  const isWeb = Platform.OS === "web";

  /** Manual-pay details + confirm/cancel. Inline card on native; inside a sheet on web (always in view). */
  const activeDetails = (a: UpiInitiate) => (
    <>
      <Body>Direct UPI payment with zero extra fee. Pay from any UPI app using these details:</Body>
      <Row label="UPI ID" value={a.payee_vpa || UPI_MERCHANT_CONFIG.payeeVpa} />
      <Row label="Payee name" value={a.payee_name || UPI_MERCHANT_CONFIG.payeeName} />
      <Row label="Reference" value={a.transaction_ref} />
      <Button title="I've paid, submit it" onPress={markManualPaid} loading={busy === "submit"} />
      <Button title="Cancel" variant="ghost" onPress={() => cancelActiveAttempt(a)} />
    </>
  );

  const open = (inv.data ?? []).filter((i) => i.can_pay && i.outstanding_balance > 0);
  const waiting = (inv.data ?? []).filter((i) => !i.can_pay && i.status === "PENDING_VERIFICATION");
  const installedPkgSet = new Set((picker?.installedApps ?? []).map((a) => a.packageName));
  const extraInstalledApps = (picker?.installedApps ?? []).filter(
    (a) => !KNOWN_UPI_APPS.some((k) => k.packageName === a.packageName),
  );

  return (
    <Screen onRefresh={() => { inv.reload(); pays.reload(); }} refreshing={inv.refreshing}>
      <Title sub="Pay by UPI. The owner confirms it, then your receipt appears here.">Rent</Title>
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {submittedNote ? (
        <Reveal>
          <Card tone="cream" style={{ flexDirection: "row", gap: space(3), alignItems: "center", marginBottom: space(3) }}>
            <ShieldCheck size={28} color={color.ok} weight="fill" />
            <Body style={{ flex: 1 }}>{submittedNote}</Body>
          </Card>
        </Reveal>
      ) : null}

      {active && !submittedNote && !isWeb ? (
        <Card style={{ gap: space(3), marginBottom: space(3), borderColor: color.accent }}>
          <Text style={[type.h2, { color: color.ink }]}>Pay {rupees(active.amount)}</Text>
          {activeDetails(active)}
        </Card>
      ) : null}

      {inv.loading ? <LoadingCards n={2} /> : inv.error && !inv.isEmptyError ? <ErrorBox message={inv.error} onRetry={inv.reload} /> : open.length || waiting.length ? (
        <View style={{ gap: space(3) }}>
          {waiting.map((i) => (
            <Card key={i.id} style={{ gap: space(2) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: space(2) }}>
                <Text style={[type.label, { color: color.ink, fontSize: 16, flex: 1 }]}>{i.invoice_type ? `${pretty(i.invoice_type)} for ` : ""}{monthName(i.billing_month)}</Text>
                <Badge label="Waiting" tone="warn" />
              </View>
              <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(i.outstanding_balance)}</Text>
              <Body muted>Waiting for your PG to confirm this payment in their bank account.</Body>
              <Button title="I haven't paid, start again" variant="secondary" loading={busy === i.id}
                onPress={() => confirmAction("Start this payment again?", "Only do this if no money has left your account. If you already paid, wait for your PG to confirm.", "Start again", () => startAgain(i), false)} />
            </Card>
          ))}
          {open.map((i, idx) => (
            <Reveal key={i.id} index={idx}>
              <Card style={{ gap: space(3) }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <View style={{ flex: 1, marginRight: space(2) }}>
                    <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>
                      {i.invoice_type ? `${pretty(i.invoice_type)} for ` : ""}{monthName(i.billing_month)}
                    </Text>
                    <Body muted style={{ fontSize: 13 }}>{i.invoice_number}</Body>
                  </View>
                  <Badge label={pretty(i.status)} tone={statusTone(i.status)} />
                </View>
                <CountUp value={i.outstanding_balance} format={rupees} style={{ fontSize: 34, fontWeight: "700", letterSpacing: -1, color: color.ink }} />
                {i.amount > i.outstanding_balance ? (
                  <Body muted>Total bill {rupees(i.amount)}, paid {rupees(i.paid_amount ?? i.amount - i.outstanding_balance)}</Body>
                ) : null}
                <Body muted>Due {fmtDate(i.due_date)}. Direct UPI, no gateway fee.</Body>
                <Button title="Pay with UPI" onPress={() => startUpiPay(i)} loading={busy === i.id} />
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
              style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
              <Receipt size={22} color={color.ink} weight="light" />
              <View style={{ flex: 1 }}>
                <Text style={[type.label, { color: color.ink }]}>{rupees(p.amount)}{monthOf(p) ? <Text style={{ color: color.ink3, fontWeight: "400" }}>{` for ${monthOf(p)}`}</Text> : null}</Text>
                <Body muted>{fmtDate(p.paid_at ?? p.created_at)}</Body>
              </View>
              <Badge label={pretty(p.status)} tone={statusTone(p.status)} />
              <CaretRight size={16} color={color.ink3} />
            </Pressable>
          ))}
        </Card>
      ) : pays.loading ? <LoadingCards n={1} /> : pays.error && !pays.isEmptyError ? <ErrorBox message={pays.error} onRetry={pays.reload} /> : <Body muted>No payments yet.</Body>}

      <Sheet
        open={!!picker}
        onClose={() => { if (picker) cancelActiveAttempt(picker.upi); }}
        title="Choose UPI app"
      >
        {picker ? (
          <View style={{ gap: space(3) }}>
            <Card tone="cream" style={{ gap: space(1), padding: space(3.5) }}>
              <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>
                {rupees(picker.upi.amount)}
              </Text>
              <Body style={{ fontWeight: "600" }}>{picker.upi.payee_name || UPI_MERCHANT_CONFIG.payeeName}</Body>
              <Body muted style={{ fontSize: 13 }}>
                {picker.upi.payee_vpa || UPI_MERCHANT_CONFIG.payeeVpa} , direct UPI, no fee
              </Body>
              <Body muted style={{ fontSize: 12 }}>Ref {picker.upi.transaction_ref}</Body>
            </Card>

            {pickerError ? <ErrorBox message={pickerError} /> : null}

            {picker.nativeModuleAvailable && picker.installedApps.length === 0 ? (
              <Card style={{ borderColor: color.warn, gap: space(1), padding: space(3.5) }}>
                <Text style={[type.label, { color: color.ink }]}>No UPI app detected on this device</Text>
                <Body muted style={{ fontSize: 13 }}>
                  Install Google Pay, PhonePe, or Navi, or tap below to try the system chooser or pay manually.
                </Body>
              </Card>
            ) : null}

            <View style={{ gap: space(2) }}>
              {KNOWN_UPI_APPS.filter((a) => a.featured || installedPkgSet.has(a.packageName)).map((app) => {
                const isInstalled = !picker.nativeModuleAvailable || installedPkgSet.has(app.packageName);
                const label = isInstalled ? app.name : app.name;
                return (
                  <Pressable
                    key={app.packageName}
                    disabled={!!launchingApp}
                    onPress={() => handleChooseUpiApp(app.packageName, app.name)}
                    accessibilityRole="button"
                    accessibilityLabel={`Pay with ${app.name}`}
                    style={({ pressed }) => ({
                      flexDirection: "row",
                      alignItems: "center",
                      justifyContent: "space-between",
                      paddingVertical: space(3.5),
                      paddingHorizontal: space(4),
                      borderRadius: radius.md,
                      backgroundColor: color.card,
                      borderWidth: 1,
                      borderColor: isInstalled ? color.line : color.cream,
                      opacity: launchingApp && launchingApp !== app.packageName ? 0.5 : pressed ? 0.85 : 1,
                    })}
                  >
                    <View style={{ flex: 1 }}>
                      <Text style={[type.label, { color: color.ink }]}>{label}</Text>
                      <Body muted style={{ fontSize: 12 }}>
                        {picker.nativeModuleAvailable
                          ? isInstalled
                            ? "Installed, opens directly"
                            : "Not detected, opens the chooser"
                          : "Opens system UPI handler"}
                      </Body>
                    </View>
                    <ArrowSquareOut size={18} color={color.ink} />
                  </Pressable>
                );
              })}

              {extraInstalledApps.map((app) => (
                <Pressable
                  key={app.packageName}
                  disabled={!!launchingApp}
                  onPress={() => handleChooseUpiApp(app.packageName, app.appName)}
                  accessibilityRole="button"
                  accessibilityLabel={`Pay with ${app.appName}`}
                  style={({ pressed }) => ({
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "space-between",
                    paddingVertical: space(3.5),
                    paddingHorizontal: space(4),
                    borderRadius: radius.md,
                    backgroundColor: color.card,
                    borderWidth: 1,
                    borderColor: color.line,
                    opacity: pressed ? 0.85 : 1,
                  })}
                >
                  <View style={{ flex: 1 }}>
                    <Text style={[type.label, { color: color.ink }]}>{app.appName}</Text>
                    <Body muted style={{ fontSize: 12 }}>Installed, opens directly</Body>
                  </View>
                  <ArrowSquareOut size={18} color={color.ink} />
                </Pressable>
              ))}
            </View>

            <Button
              title="Other UPI app"
              variant="secondary"
              loading={launchingApp === "GENERIC_CHOOSER"}
              disabled={!!launchingApp}
              onPress={() => handleChooseUpiApp(null, "UPI chooser")}
            />
            <Button
              title="Show UPI ID instead"
              variant="ghost"
              disabled={!!launchingApp}
              onPress={() => {
                setActive(picker.upi);
                setPicker(null);
                setPickerError(null);
              }}
            />
            <Button
              title="Cancel payment"
              variant="ghost"
              disabled={!!launchingApp}
              onPress={() => cancelActiveAttempt(picker.upi)}
            />
          </View>
        ) : null}
      </Sheet>

      {isWeb ? (
        <Sheet
          open={!!active && !submittedNote && !picker}
          onClose={() => { if (active) cancelActiveAttempt(active); }}
          title={active ? `Pay ${rupees(active.amount)}` : "Pay"}
        >
          {active ? (
            <View style={{ gap: space(3) }}>
              {error ? <ErrorBox message={error} /> : null}
              {activeDetails(active)}
            </View>
          ) : null}
        </Sheet>
      ) : null}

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
            {receipt.transaction_ref ? <Row label="TXN ref" value={receipt.transaction_ref} /> : null}
            {receipt.bank_reference ? <Row label="UTR / Bank ref" value={receipt.bank_reference} /> : null}
            {receipt.transaction_reference && receipt.transaction_reference !== receipt.payment_number && receipt.transaction_reference !== receipt.bank_reference ? (
              <Row label="UPI reference" value={receipt.transaction_reference} />
            ) : null}
            {receipt.receipt_id ? (
              <View style={{ marginTop: space(4) }}>
                <Button
                  title="Download receipt PDF"
                  variant="secondary"
                  loading={receiptBusy}
                  icon={<FilePdf size={18} color={color.ink} />}
                  onPress={() => downloadReceiptPdf(receipt)}
                />
              </View>
            ) : null}
          </View>
        ) : null}
      </Sheet>
    </Screen>
  );
}
