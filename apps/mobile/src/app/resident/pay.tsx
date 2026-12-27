import { useEffect, useEffectEvent, useRef, useState } from "react";
import { AppState, Platform, Pressable, Share, Text, View } from "react-native";
import { ArrowSquareOut, CaretRight, CheckCircle, FilePdf, Receipt, ShieldCheck } from "@/components/icons";
import { Brand } from "@/components/brand";
import { Divider, confirmAction, nice } from "@/components/kit";
import { CountUp, Reveal, Sheet, toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, H2, LoadingCards, Row, Screen, Title, pretty } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDateDMY, monthName } from "@/lib/dates";
import { t, tEn, tOr, useI18n, type Key } from "@/lib/i18n";
import { downloadInvoicePdf } from "@/lib/invoice-pdf";
import { color, radius, rupees, space, type } from "@/lib/theme";
import { KNOWN_UPI_APPS, discoverInstalledUpiApps, launchDirectUpiIntent, upiAppLabel } from "@/lib/upi";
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

type ProfileMini = {
  full_name: string;
  stay_details: { property_name: string; room_number?: string; bed_number?: string; monthly_rent: number };
};
type DepositMini = { deposit_held: number };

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
  /** The note on the owner's bank statement, e.g. "Rent 2026-12 Room 101 Asha". */
  note?: string;
};

type PickerState = {
  invoice: Invoice;
  upi: UpiInitiate;
  nativeModuleAvailable: boolean;
  installedApps: InstalledUpiApp[];
};

type InvoiceView = {
  propertyName: string;
  residentName: string;
  roomNumber?: string;
  bedNumber?: string;
  invoiceNumber: string;
  receiptNumber?: string;
  billingMonth: string;
  monthlyRent?: number;
  securityDeposit?: number;
  otherChargesLabel?: string;
  otherChargesAmount?: number;
  totalAmount: number;
  amountPaid: number;
  remainingBalance: number;
  paymentMethod?: string;
  paymentDate?: string;
  /** English, for the PDF (which stays English); the screen shows `statusRaw` in the chosen language. */
  paymentStatus: string;
  statusRaw?: string;
  modeRaw?: string;
  transactionRef?: string;
};

/** "INV-202602-..." -> "February 2026" */
const monthOf = (p: Payment) => {
  if (p.billing_month) return monthName(p.billing_month);
  const m = p.invoice_number?.match(/INV-(\d{4})(\d{2})/);
  return m ? monthName(`${m[1]}-${m[2]}`) : null;
};

const payStatusKey = (raw?: string): Key | null => {
  const s = (raw ?? "").toUpperCase();
  if (s === "SUCCESS" || s === "PAID") return "pay.st.paid";
  // "Pending" meant three things; say which one it is.
  if (s === "PENDING_VERIFICATION" || s === "SUBMITTED") return "pay.st.waiting";
  if (s === "PENDING") return "pay.st.unpaid";
  if (s === "PARTIALLY_PAID") return "pay.st.partPaid";
  if (s === "FAILED" || s === "REJECTED") return "pay.st.failed";
  if (s === "CANCELLED") return "pay.st.cancelled";
  return null;
};
/** English: goes into the invoice PDF. */
const payStatusLabel = (raw?: string): string => { const k = payStatusKey(raw); return k ? tEn(k) : pretty(raw); };
/** In the resident's language: shown on screen. */
const payStatusText = (raw?: string): string => { const k = payStatusKey(raw); return k ? t(k) : pretty(raw); };
const invoiceTypeText = (v?: string) => tOr(`invoiceType.${(v ?? "").toUpperCase()}`, pretty(v));
const payModeText = (v?: string) => tOr(`payMode.${(v ?? "").toUpperCase()}`, nice(v));

const payStatusTone = (raw?: string): "ok" | "warn" | "bad" | "neutral" => {
  const s = (raw ?? "").toUpperCase();
  if (s === "SUCCESS" || s === "PAID") return "ok";
  if (s === "PENDING" || s === "PENDING_VERIFICATION" || s === "SUBMITTED" || s === "PARTIALLY_PAID") return "warn";
  if (s === "FAILED" || s === "REJECTED" || s === "OVERDUE") return "bad";
  return "neutral";
};

const newAttemptKey = (invoiceId: string) =>
  `upi-${invoiceId}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/**
 * Resident Rent & Invoice screen:
 * - A UPI payment shows as Paid only once the owner confirms it against their bank. The resident tells the
 *   owner with "I've paid" (or their UPI app reports success); after that they can no longer cancel it.
 * - Closing a sheet only closes it: it never cancels a payment that may already have left their bank.
 * - Pending payments poll automatically while app is active.
 * - Cash payments remain manually confirmed by the owner.
 * - Professional Invoice preview and real PDF generation with Smart Group PG logo.
 */
export default function Pay() {
  useI18n(); // re-render on a language change (this screen also uses the plain `t` helpers above)
  const inv = useData<Invoice[]>("/resident/invoices");
  const pays = useData<Payment[]>("/resident/payments");
  const profile = useData<ProfileMini>("/resident/profile");
  const deposit = useData<DepositMini>("/resident/deposit");

  const [active, setActive] = useState<UpiInitiate | null>(null);
  const [picker, setPicker] = useState<PickerState | null>(null);
  const [pickerError, setPickerError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [launchingApp, setLaunchingApp] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submittedNote, setSubmittedNote] = useState<string | null>(null);
  const [invoiceView, setInvoiceView] = useState<InvoiceView | null>(null);
  const [pdfBusy, setPdfBusy] = useState(false);

  const pending = useRef<UpiInitiate | null>(null);
  const attemptKeys = useRef<Record<string, string>>({});

  const onReturnFromUpi = useEffectEvent(async () => {
    const p = pending.current;
    if (!p) return;
    pending.current = null;
    // Coming back is not proof of paying: keep the payment open and let them say "I've paid".
    setActive(p);
  });

  useEffect(() => {
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") onReturnFromUpi();
    });
    return () => sub.remove();
  }, []);

  // Poll automatically while any payment is awaiting backend verification
  const hasWaiting =
    (inv.data ?? []).some((i) => i.status === "PENDING_VERIFICATION") ||
    (pays.data ?? []).some((p) => ["PENDING", "PENDING_VERIFICATION"].includes((p.status ?? "").toUpperCase()));
  const reloadInv = inv.reload;
  const reloadPays = pays.reload;
  useEffect(() => {
    if (!hasWaiting) return;
    const id = setInterval(() => {
      if (AppState.currentState === "active") {
        reloadInv();
        reloadPays();
      }
    }, 30_000);
    return () => clearInterval(id);
  }, [hasWaiting, reloadInv, reloadPays]);

  const buildFromInvoice = (i: Invoice): InvoiceView => {
    const matched = (pays.data ?? []).find(
      (p) => p.invoice_number === i.invoice_number || (i.billing_month && p.billing_month === i.billing_month),
    );
    const paid = i.paid_amount ?? Math.max(0, i.amount - i.outstanding_balance);
    const isRent = !i.invoice_type || i.invoice_type.toUpperCase() === "RENT";
    return {
      propertyName: profile.data?.stay_details.property_name ?? "Smart Group PGs",
      residentName: profile.data?.full_name ?? "Resident",
      roomNumber: profile.data?.stay_details.room_number,
      bedNumber: profile.data?.stay_details.bed_number,
      invoiceNumber: i.invoice_number,
      receiptNumber: matched?.receipt_number ?? undefined,
      billingMonth: monthName(i.billing_month),
      monthlyRent: isRent ? i.amount : profile.data?.stay_details.monthly_rent,
      securityDeposit: deposit.data?.deposit_held || undefined,
      otherChargesLabel: !isRent ? pretty(i.invoice_type) : undefined,
      otherChargesAmount: !isRent ? i.amount : undefined,
      totalAmount: i.amount,
      amountPaid: paid,
      remainingBalance: i.outstanding_balance,
      paymentMethod: matched?.payment_mode ? nice(matched.payment_mode) : undefined,
      paymentDate: matched ? fmtDateDMY(matched.paid_at ?? matched.created_at) : undefined,
      paymentStatus: payStatusLabel(i.status),
      statusRaw: i.status,
      modeRaw: matched?.payment_mode,
      transactionRef: matched?.bank_reference || matched?.transaction_ref || matched?.transaction_reference || undefined,
    };
  };

  const buildFromPayment = (p: Payment): InvoiceView => {
    const isPaid = ["SUCCESS", "PAID"].includes((p.status ?? "").toUpperCase());
    const matchedInv = (inv.data ?? []).find(
      (i) => i.invoice_number === p.invoice_number || (p.billing_month && i.billing_month === p.billing_month),
    );
    const total = matchedInv ? matchedInv.amount : p.amount;
    const paidAmt = isPaid ? p.amount : 0;
    const remaining = matchedInv ? matchedInv.outstanding_balance : Math.max(0, total - paidAmt);
    const isRent = !matchedInv?.invoice_type || matchedInv.invoice_type.toUpperCase() === "RENT";
    return {
      propertyName: profile.data?.stay_details.property_name ?? "Smart Group PGs",
      residentName: profile.data?.full_name ?? "Resident",
      roomNumber: profile.data?.stay_details.room_number,
      bedNumber: profile.data?.stay_details.bed_number,
      invoiceNumber: p.invoice_number ?? p.payment_number ?? "-",
      receiptNumber: p.receipt_number ?? undefined,
      billingMonth: monthOf(p) ?? "-",
      monthlyRent: isRent ? (profile.data?.stay_details.monthly_rent || p.amount) : profile.data?.stay_details.monthly_rent,
      securityDeposit: deposit.data?.deposit_held || undefined,
      otherChargesLabel: !isRent && matchedInv?.invoice_type ? pretty(matchedInv.invoice_type) : undefined,
      otherChargesAmount: !isRent && matchedInv ? matchedInv.amount : undefined,
      totalAmount: total,
      amountPaid: paidAmt,
      remainingBalance: remaining,
      paymentMethod: p.payment_mode ? nice(p.payment_mode) : undefined,
      paymentDate: fmtDateDMY(p.paid_at ?? p.created_at),
      paymentStatus: payStatusLabel(p.status),
      statusRaw: p.status,
      modeRaw: p.payment_mode,
      transactionRef: p.bank_reference || p.transaction_ref || p.transaction_reference || undefined,
    };
  };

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
      const res = await launchDirectUpiIntent(upi.upi_uri, packageName, t("pay.chooserTitle", { amount: rupees(upi.amount) }));

      if (res.mode === "linking") {
        setPicker(null);
        if (res.launched) {
          pending.current = upi;
          setActive(upi);
        } else {
          setActive(upi);
          setError(res.error ?? t("pay.noUpiOpened"));
        }
        return;
      }

      const outcome = res.outcome;
      const usedPkg = outcome.appPackage ?? packageName ?? undefined;

      if (outcome.status === "NO_UPI_APP") {
        setPicker(null);
        setActive(upi);
        setError(t("pay.noUpiInstalled"));
        return;
      }

      if (outcome.status === "LAUNCH_ERROR") {
        setPickerError(outcome.message || t("pay.couldNotOpen", { app: label }));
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
        toast(t("pay.cancelled"), "info");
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
        setError(outcome.responseCode ? t("pay.failedCode", { code: outcome.responseCode }) : t("pay.failed"));
        inv.reload();
        pays.reload();
        return;
      }

      // CRITICAL: Never mark Paid from client UPI callback alone; backend verification settles it.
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
      setSubmittedNote(t("pay.pendingVia", { app: upiAppLabel(usedPkg) ?? label, ref: refHint }));
      inv.reload();
      pays.reload();
    } catch (e) {
      setError((e as Error).message || t("pay.unable"));
    } finally {
      setLaunchingApp(null);
    }
  }

  /** "I've paid": tells the owner to look for the money. Until the owner confirms, it shows as waiting. */
  async function reportPaid(upi: UpiInitiate) {
    setBusy(`paid-${upi.payment_id}`);
    try {
      await api(`/payments/upi/${upi.payment_id}/return`, { method: "POST", json: {} });
      pending.current = null;
      setActive(null);
      setPicker(null);
      setSubmittedNote(t("pay.told", { amount: rupees(upi.amount) }));
      inv.reload();
      pays.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setBusy(null);
    }
  }

  async function copyUpiId(vpa: string) {
    if (Platform.OS === "web" && typeof navigator !== "undefined" && navigator.clipboard) {
      try { await navigator.clipboard.writeText(vpa); toast(t("pay.copied")); } catch { toast(t("pay.copyFail"), "error"); }
    } else {
      Share.share({ message: vpa }).catch(() => {});
    }
  }

  /** Closing a sheet keeps the payment as it is: they may already have paid in another app. */
  function closeSheets() {
    setPicker(null);
    setPickerError(null);
    setActive(null);
  }

  async function cancelActiveAttempt(upi: UpiInitiate) {
    attemptKeys.current = {};
    pending.current = null;
    setPicker(null);
    setActive(null);
    setPickerError(null);
    try {
      await api(`/payments/upi/${upi.payment_id}/cancel`, { method: "POST", json: {} });
      toast(t("pay.cancelled"), "info");
    } catch (e) {
      toast((e as Error).message, "error");
    }
    inv.reload();
    pays.reload();
  }

  async function startCashPay(invoice: Invoice) {
    setBusy(`cash-${invoice.id}`);
    setError(null);
    setSubmittedNote(null);
    try {
      const idempotencyKey = `cash-${invoice.id}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
      await api("/payments/cash/initiate", {
        method: "POST",
        json: { invoice_id: invoice.id, idempotency_key: idempotencyKey },
      });
      setSubmittedNote(t("pay.cashSubmitted"));
      inv.reload();
      pays.reload();
    } catch (e) {
      const message = (e as Error).message;
      setError(message);
      toast(message, "error");
    } finally {
      setBusy(null);
    }
  }

  async function handleDownloadInvoice(v: InvoiceView) {
    setPdfBusy(true);
    try {
      await downloadInvoicePdf(v);
      toast(t("pay.pdfReady"));
    } catch (e) {
      toast((e as Error).message || t("pay.pdfFail"), "error");
    } finally {
      setPdfBusy(false);
    }
  }

  const isWeb = Platform.OS === "web";

  // Pay to this UPI ID in any UPI app, then tap "I've paid" so the PG knows to look for it.
  const activeDetails = (a: UpiInitiate) => (
    <>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
        <View style={{ flex: 1 }}><Row label={t("pay.upiId")} value={<Text selectable style={{ color: color.ink, fontWeight: "600" }}>{a.payee_vpa}</Text>} /></View>
        <Button title={Platform.OS === "web" ? t("pay.copy") : t("pay.share")} variant="secondary" onPress={() => copyUpiId(a.payee_vpa)} />
      </View>
      <Row label={t("pay.payee")} value={a.payee_name} />
      <Row label={t("pay.amount")} value={rupees(a.amount)} />
      {a.note ? <Row label={t("pay.noteToAdd")} value={<Text selectable style={{ color: color.ink }}>{a.note}</Text>} /> : null}
      <Body muted>{t(a.note ? "pay.howToNote" : "pay.howTo", { amount: rupees(a.amount) })}</Body>
      <Button title={t("pay.iPaid")} onPress={() => reportPaid(a)} loading={busy === `paid-${a.payment_id}`} />
      <Button title={t("pay.didntPay")} variant="ghost" onPress={() => cancelActiveAttempt(a)} disabled={busy === `paid-${a.payment_id}`} />
    </>
  );

  const open = (inv.data ?? []).filter((i) => i.can_pay && i.outstanding_balance > 0);
  const waiting = (inv.data ?? []).filter((i) => !i.can_pay && i.status === "PENDING_VERIFICATION");
  const installedPkgSet = new Set((picker?.installedApps ?? []).map((a) => a.packageName));
  const extraInstalledApps = (picker?.installedApps ?? []).filter(
    (a) => !KNOWN_UPI_APPS.some((k) => k.packageName === a.packageName),
  );

  return (
    <Screen onRefresh={() => { inv.reload(); pays.reload(); profile.reload(); deposit.reload(); }} refreshing={inv.refreshing}>
      <Title>{t("pay.title")}</Title>
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {submittedNote ? (
        <Reveal>
          <Card tone="cream" style={{ flexDirection: "row", gap: space(3), alignItems: "center", marginBottom: space(3) }}>
            <ShieldCheck size={24} color={color.ok} weight="fill" />
            <Body style={{ flex: 1 }}>{submittedNote}</Body>
          </Card>
        </Reveal>
      ) : null}

      {active && !submittedNote && !isWeb ? (
        <Card style={{ gap: space(3), marginBottom: space(3), borderColor: color.accent }}>
          <Text style={[type.h2, { color: color.ink }]}>{t("pay.payAmount", { amount: rupees(active.amount) })}</Text>
          {activeDetails(active)}
        </Card>
      ) : null}

      {inv.loading ? <LoadingCards n={2} /> : inv.error && !inv.isEmptyError ? <ErrorBox message={inv.error} onRetry={inv.reload} /> : open.length || waiting.length ? (
        <View style={{ gap: space(3) }}>
          {waiting.map((i) => {
            const pendingCash = (pays.data ?? []).some(
              (p) => (p.payment_mode ?? "").toUpperCase() === "CASH" && p.status === "PENDING_VERIFICATION" && (p.invoice_number === i.invoice_number || monthOf(p) === monthName(i.billing_month)),
            );
            return (
              <Card key={i.id} style={{ gap: space(2.5) }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: space(2) }}>
                  <Text style={[type.label, { color: color.ink, fontSize: 16, flex: 1 }]}>
                    {i.invoice_type ? `${invoiceTypeText(i.invoice_type)} · ` : ""}{monthName(i.billing_month)}
                  </Text>
                  <Badge label={t("pay.st.unpaid")} tone="warn" />
                </View>
                <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>{rupees(i.outstanding_balance)}</Text>
                <Body muted>{pendingCash
                  ? t("pay.cashWaiting")
                  : t("pay.saidPaid")}</Body>
                <View style={{ flexDirection: "row", gap: space(2) }}>
                  <Button title={t("pay.viewInvoice")} variant="secondary" icon={<FilePdf size={17} color={color.ink} />} onPress={() => setInvoiceView(buildFromInvoice(i))} style={{ flex: 1 }} />
                </View>
              </Card>
            );
          })}
          {open.map((i, idx) => (
            <Reveal key={i.id} index={idx}>
              <Card style={{ gap: space(3) }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <View style={{ flex: 1, marginRight: space(2) }}>
                    <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>
                      {i.invoice_type ? `${invoiceTypeText(i.invoice_type)} · ` : ""}{monthName(i.billing_month)}
                    </Text>
                    <Body muted style={{ fontSize: 13 }}>{i.invoice_number}</Body>
                  </View>
                  <Badge label={payStatusText(i.status)} tone={payStatusTone(i.status)} />
                </View>
                <CountUp value={i.outstanding_balance} format={rupees} style={{ fontSize: 34, fontWeight: "700", letterSpacing: -1, color: color.ink }} />
                {i.amount > i.outstanding_balance ? (
                  <Body muted>{t("pay.totalPaid", { total: rupees(i.amount), paid: rupees(i.paid_amount ?? i.amount - i.outstanding_balance) })}</Body>
                ) : null}
                <Body muted>{t("pay.due", { date: fmtDateDMY(i.due_date) })}</Body>
                <Button title={t("pay.payUpi")} onPress={() => startUpiPay(i)} loading={busy === i.id} style={{ alignSelf: "stretch" }} />
                <View style={{ flexDirection: "row", gap: space(2) }}>
                  <Button
                    title={t("pay.payCash")}
                    variant="secondary"
                    style={{ flex: 1 }}
                    loading={busy === `cash-${i.id}`}
                    onPress={() => confirmAction(t("pay.cashQ"), t("pay.cashQBody", { amount: rupees(i.outstanding_balance) }), t("pay.submitCash"), () => startCashPay(i), false, t("common.cancel"))}
                  />
                  <Button title={t("pay.invoice")} variant="secondary" icon={<FilePdf size={17} color={color.ink} />} onPress={() => setInvoiceView(buildFromInvoice(i))} style={{ flex: 1 }} />
                </View>
              </Card>
            </Reveal>
          ))}
        </View>
      ) : (
        <Empty icon={<CheckCircle size={44} color={color.ok} weight="fill" />} title={t("pay.allPaid")} body={t("pay.noDue")} />
      )}

      <H2>{t("pay.history")}</H2>
      {pays.data?.length ? (
        <Card style={{ paddingVertical: space(2) }}>
          {pays.data.slice(0, 15).map((p, idx) => (
            <Pressable key={p.id ?? idx} onPress={() => setInvoiceView(buildFromPayment(p))} accessibilityRole="button" accessibilityLabel={t("pay.invoiceFor", { amount: rupees(p.amount) })}
              style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
              <Receipt size={22} color={color.accent} weight="regular" />
              <View style={{ flex: 1 }}>
                <Text style={[type.label, { color: color.ink }]}>
                  {rupees(p.amount)}{monthOf(p) ? <Text style={{ color: color.ink3, fontWeight: "400" }}>{` · ${monthOf(p)}`}</Text> : null}
                </Text>
                <Body muted style={{ fontSize: 13 }}>
                  {[fmtDateDMY(p.paid_at ?? p.created_at), p.payment_mode ? payModeText(p.payment_mode) : null].filter(Boolean).join(" · ")}
                </Body>
              </View>
              <Badge label={payStatusText(p.status)} tone={payStatusTone(p.status)} />
              <CaretRight size={16} color={color.ink3} />
            </Pressable>
          ))}
        </Card>
      ) : pays.loading ? <LoadingCards n={1} /> : pays.error && !pays.isEmptyError ? <ErrorBox message={pays.error} onRetry={pays.reload} /> : <Body muted>{t("pay.noPayments")}</Body>}

      <Sheet
        open={!!picker}
        onClose={closeSheets}
        title={t("pay.chooseApp")}
      >
        {picker ? (
          <View style={{ gap: space(3) }}>
            <Card tone="cream" style={{ gap: space(1), padding: space(3.5) }}>
              <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: color.ink }}>
                {rupees(picker.upi.amount)}
              </Text>
              <Body style={{ fontWeight: "600" }}>{picker.upi.payee_name}</Body>
              <Body muted style={{ fontSize: 13 }}>{picker.upi.payee_vpa}</Body>
              <Body muted style={{ fontSize: 12 }}>{t("pay.ref", { ref: picker.upi.transaction_ref })}</Body>
            </Card>

            {pickerError ? <ErrorBox message={pickerError} /> : null}

            <View style={{ gap: space(2) }}>
              {KNOWN_UPI_APPS.filter((a) => a.featured || installedPkgSet.has(a.packageName)).map((app) => {
                const isInstalled = !picker.nativeModuleAvailable || installedPkgSet.has(app.packageName);
                return (
                  <Pressable
                    key={app.packageName}
                    disabled={!!launchingApp}
                    onPress={() => handleChooseUpiApp(app.packageName, app.name)}
                    accessibilityRole="button"
                    accessibilityLabel={t("pay.payWith", { app: app.name })}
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
                    <Text style={[type.label, { color: color.ink }]}>{app.name}</Text>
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
                  <Text style={[type.label, { color: color.ink }]}>{app.appName}</Text>
                  <ArrowSquareOut size={18} color={color.ink} />
                </Pressable>
              ))}
            </View>

            <Button
              title={t("pay.otherApp")}
              variant="secondary"
              loading={launchingApp === "GENERIC_CHOOSER"}
              disabled={!!launchingApp}
              onPress={() => handleChooseUpiApp(null, "UPI chooser")}
            />
            <Button
              title={t("pay.toUpiId")}
              variant="ghost"
              disabled={!!launchingApp}
              onPress={() => { setActive(picker.upi); setPicker(null); setPickerError(null); }}
            />
            <Button title={t("pay.alreadyPaid")} variant="ghost" disabled={!!launchingApp} onPress={() => reportPaid(picker.upi)} />
          </View>
        ) : null}
      </Sheet>

      {isWeb ? (
        <Sheet
          open={!!active && !submittedNote && !picker}
          onClose={closeSheets}
          title={active ? t("pay.payAmount", { amount: rupees(active.amount) }) : t("pay.pay")}
        >
          {active ? (
            <View style={{ gap: space(3) }}>
              {error ? <ErrorBox message={error} /> : null}
              {activeDetails(active)}
            </View>
          ) : null}
        </Sheet>
      ) : null}

      {/* Professional Invoice Preview & PDF Download */}
      <Sheet open={!!invoiceView} onClose={() => setInvoiceView(null)} title={t("pay.invoice")}>
        {invoiceView ? (
          <View style={{ gap: space(3) }}>
            <View style={{ backgroundColor: "#143d2c", borderRadius: radius.md, padding: space(4), gap: space(2) }}>
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(2) }}>
                <View style={{ backgroundColor: "#ffffff", borderRadius: radius.sm, paddingHorizontal: space(2), paddingVertical: space(1) }}>
                  <Brand suffix="PGs" size={18} />
                </View>
                <Badge label={payStatusText(invoiceView.statusRaw)} tone={payStatusTone(invoiceView.statusRaw)} />
              </View>
              <Text style={[type.label, { color: "#fdfefd", fontSize: 16 }]}>{invoiceView.propertyName}</Text>
              <Text style={[type.small, { color: "#c8e6d5" }]}>{t("pay.invoiceNo", { n: invoiceView.invoiceNumber })}</Text>
            </View>

            <Card tone="cream" style={{ gap: space(1), paddingVertical: space(2.5) }}>
              <Row label={t("pay.resident")} value={invoiceView.residentName} />
              {invoiceView.roomNumber || invoiceView.bedNumber ? (
                <Row label={t("pay.roomBed")} value={`${invoiceView.roomNumber ?? "-"} / ${invoiceView.bedNumber ?? "-"}`} />
              ) : null}
              <Row label={t("pay.billingMonth")} value={invoiceView.billingMonth} />
              {invoiceView.receiptNumber ? <Row label={t("pay.receiptNo")} value={invoiceView.receiptNumber} /> : null}
            </Card>

            <Card style={{ gap: space(1), paddingVertical: space(2.5) }}>
              {invoiceView.monthlyRent != null && invoiceView.monthlyRent > 0 ? (
                <Row label={t("pay.monthlyRent")} value={rupees(invoiceView.monthlyRent)} />
              ) : null}
              {invoiceView.otherChargesAmount != null && invoiceView.otherChargesAmount > 0 ? (
                <Row label={invoiceView.otherChargesLabel ? invoiceTypeText(invoiceView.otherChargesLabel.toUpperCase().replace(/ /g, "_")) : t("pay.otherCharges")} value={rupees(invoiceView.otherChargesAmount)} />
              ) : null}
              {invoiceView.securityDeposit != null && invoiceView.securityDeposit > 0 ? (
                <Row label={t("pay.depositHeld")} value={rupees(invoiceView.securityDeposit)} />
              ) : null}
              <Divider />
              <Row label={t("pay.total")} value={<Text style={{ fontWeight: "700", color: color.ink }}>{rupees(invoiceView.totalAmount)}</Text>} />
              <Row label={t("pay.amountPaid")} value={<Text style={{ fontWeight: "700", color: color.ok }}>{rupees(invoiceView.amountPaid)}</Text>} />
              <Row label={t("pay.remaining")} value={<Text style={{ fontWeight: "700", color: invoiceView.remainingBalance > 0 ? color.bad : color.ink }}>{rupees(invoiceView.remainingBalance)}</Text>} />
            </Card>

            <Card style={{ gap: space(1), paddingVertical: space(2.5) }}>
              {invoiceView.paymentMethod ? <Row label={t("pay.method")} value={invoiceView.modeRaw ? payModeText(invoiceView.modeRaw) : invoiceView.paymentMethod} /> : null}
              {invoiceView.paymentDate ? <Row label={t("pay.date")} value={invoiceView.paymentDate} /> : null}
              {invoiceView.transactionRef ? <Row label={t("pay.refUtr")} value={invoiceView.transactionRef} /> : null}
              <Row label={t("pay.status")} value={payStatusText(invoiceView.statusRaw)} />
            </Card>

            <Button
              title={t("pay.download")}
              loading={pdfBusy}
              icon={<FilePdf size={18} color={color.onAccent} weight="bold" />}
              onPress={() => handleDownloadInvoice(invoiceView)}
            />
          </View>
        ) : null}
      </Sheet>
    </Screen>
  );
}
