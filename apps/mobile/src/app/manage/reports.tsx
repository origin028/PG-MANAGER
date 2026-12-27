import { useEffect, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { CaretLeft, CaretRight, Export, MagnifyingGlass, X } from "@/components/icons";
import { Header, NoPropertyState, PropertyPicker, nice } from "@/components/kit";
import { Badge, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, pretty, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDateDMY } from "@/lib/dates";
import { downloadProtected } from "@/lib/download";
import { MAX_FONT_SCALE, useFontScale, useWide } from "@/lib/layout";
import { listOf, useProperties } from "@/lib/owner";
import { brandBlack, color, onBrandBlack, radius, rupees, space, type } from "@/lib/theme";
import { fetchAll, useData, usePaged } from "@/lib/use-data";

const ym = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
const monthLabel = (m: string) => new Date(`${m}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
const shiftMonth = (m: string, by: number) => { const d = new Date(`${m}-01T00:00:00`); d.setMonth(d.getMonth() + by); return ym(d); };

/** One month's payments, bills, deposits and expenses as a CSV the owner can send to their accountant. */
function AccountantExport({ current, propertyName, many, onError }: { current: string; propertyName: string; many: boolean; onError: (m: string) => void }) {
  const thisMonth = ym(new Date());
  const [month, setMonth] = useState(thisMonth);
  const [scope, setScope] = useState<"one" | "all">("one");
  const [busy, setBusy] = useState(false);
  const all = many && scope === "all";
  const download = () => {
    setBusy(true);
    downloadProtected(`/reports/accounts/export?month=${month}${all ? "" : `&property_id=${current}`}`, `accounts_${month}.csv`, "text/csv")
      .catch((e) => onError((e as Error).message))
      .finally(() => setBusy(false));
  };
  return (
    <Card style={{ marginBottom: space(4) }}>
      <Text style={[type.h2, { color: color.ink }]}>For your accountant</Text>
      <Text style={[type.small, { color: color.ink3, marginTop: space(1), marginBottom: space(3) }]}>
        Payments received, bills raised, deposits and expenses for one month, with totals. Opens in Excel.
      </Text>
      <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: space(3) }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, padding: 2 }}>
          <Pressable onPress={() => setMonth(shiftMonth(month, -1))} hitSlop={8} accessibilityLabel="Previous month" style={{ padding: space(2) }}><CaretLeft size={18} color={color.ink} /></Pressable>
          <Text style={[type.label, { color: color.ink, minWidth: 130, textAlign: "center" }]}>{monthLabel(month)}</Text>
          <Pressable onPress={() => month < thisMonth && setMonth(shiftMonth(month, 1))} hitSlop={8} accessibilityLabel="Next month" style={{ padding: space(2), opacity: month < thisMonth ? 1 : 0.3 }}><CaretRight size={18} color={color.ink} /></Pressable>
        </View>
        {many ? (
          <Segmented value={scope} onChange={setScope} options={[{ value: "one", label: propertyName || "This PG" }, { value: "all", label: "All PGs" }]} />
        ) : null}
        <Button title="Download for accountant" icon={<Export size={16} color={color.ink} />} variant="secondary" loading={busy} onPress={download} />
      </View>
    </Card>
  );
}

type OccSummary = { total_beds: number; occupied_beds: number; available_beds: number; occupancy_rate_percent: number };
type FinanceSummary = { current: { collected: number; unpaid_now: number; residents: number; beds: number } };
type Res = {
  id: string;
  full_name: string;
  phone?: string;
  room_number?: string;
  bed_number?: string;
  bed_id?: string | null;
  monthly_rent?: number;
  security_deposit?: number;
  check_in_date?: string | null;
  property_name?: string;
  status: string;
};
type Invoice = { id: string; invoice_number?: string; billing_month?: string; invoice_type?: string; amount: number; paid_amount: number; due_date?: string; status: string; resident_id?: string; resident_name?: string; room_number?: string };
type PayRow = {
  id: string;
  resident_id?: string;
  resident_name?: string;
  room_number?: string;
  invoice_number?: string;
  billing_month?: string;
  amount: number;
  payment_mode?: string;
  status: string;
  paid_at?: string | null;
  created_at?: string | null;
  receipt_number?: string | null;
  transaction_ref?: string | null;
  bank_reference?: string | null;
};
type Room = { id: string; room_number: string; floor_number: number; is_active: boolean; total_beds: number };
type Floor = { floor_number: number; rooms: Room[] };
type BedItem = { id: string; bed_number: string; status: string; is_deleted?: boolean; is_active?: boolean; resident_id?: string | null; resident_name?: string | null };
type OccupancyRow = {
  key: string;
  residentName: string;
  propertyName: string;
  roomNumber: string;
  bedNumber: string;
  bedStatus: string;
  monthlyRent: number | null;
  deposit: number | null;
  checkInDate: string | null;
  occupied: boolean;
};

const shortMonth = (ym?: string | null) => {
  if (!ym) return "-";
  const iso = ym.slice(0, 7);
  if (!/^\d{4}-\d{2}$/.test(iso)) return ym;
  return new Date(`${iso}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
};

const payDateAndMonth = (dateIso?: string | null, monthIso?: string | null) => {
  const d = fmtDateDMY(dateIso);
  const m = shortMonth(monthIso || (dateIso ? dateIso.slice(0, 7) : null));
  if (d !== "-" && m !== "-") return `${d} · ${m}`;
  return d !== "-" ? d : m;
};

function buildLookup(residents: Res[]) {
  const byId = new Map<string, Res>();
  const byName = new Map<string, Res[]>();
  for (const r of residents) {
    byId.set(r.id, r);
    const k = (r.full_name ?? "").trim().toLowerCase();
    if (k) byName.set(k, [...(byName.get(k) ?? []), r]);
  }
  return (id?: string | null, name?: string | null): Res | undefined => {
    if (id && byId.has(id)) return byId.get(id);
    const k = (name ?? "").trim().toLowerCase();
    const list = k ? byName.get(k) : undefined;
    return list?.length === 1 ? list[0] : undefined;
  };
}

function TableHeader({ cols }: { cols: { label: string; width: number; align?: "left" | "center" | "right" }[] }) {
  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(2.5), borderBottomWidth: 1, borderBottomColor: color.line }}>
      {cols.map((c, i) => (
        <Text key={c.label} style={[type.small, { ...(i === 0 ? { flex: 1, minWidth: c.width } : { width: c.width }), color: color.ink3, fontWeight: "700", textAlign: c.align ?? "left" }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>
          {c.label}
        </Text>
      ))}
    </View>
  );
}

/** Column widths grow with the phone's text size, so scaled text is not cut off; the table
 * already scrolls sideways, so wider columns just mean more scrolling. */
function useScaledCols<T extends { width: number }>(cols: T[]): T[] {
  const scale = useFontScale();
  return scale === 1 ? cols : cols.map((c) => ({ ...c, width: Math.round(c.width * scale) }));
}

const PAY_COLS = [
  { label: "Resident Name", width: 145 },
  { label: "Property", width: 130 },
  { label: "Room No.", width: 74, align: "center" as const },
  { label: "Mobile No.", width: 112, align: "center" as const },
  { label: "Deposit", width: 92, align: "right" as const },
  { label: "Monthly Rent", width: 102, align: "right" as const },
  { label: "Paid", width: 92, align: "right" as const },
  { label: "Payment Type", width: 102, align: "center" as const },
  { label: "Due", width: 92, align: "right" as const },
  { label: "Payment Date & Month", width: 162, align: "center" as const },
  { label: "Receipt No.", width: 130, align: "right" as const },
];

const OCC_COLS = [
  { label: "Resident Name", width: 150 },
  { label: "Property Name", width: 136 },
  { label: "Room No.", width: 76, align: "center" as const },
  { label: "Bed No.", width: 70, align: "center" as const },
  { label: "Bed Status", width: 106, align: "center" as const },
  { label: "Monthly Rent", width: 102, align: "right" as const },
  { label: "Deposit", width: 94, align: "right" as const },
  { label: "Check-in Date", width: 106, align: "right" as const },
];

function OccupancyTable({ propertyId, propertyName, search }: { propertyId: string; propertyName: string; search: string }) {
  const OCC = useScaledCols(OCC_COLS);
  const fw = useData<{ floors: Floor[] }>(`/rooms/floor-wise?property_id=${propertyId}`);
  const activeRes = useData<Res[]>(`/residents?status=ACTIVE&property_id=${propertyId}`, fetchAll);
  const noticeRes = useData<Res[]>(`/residents?status=NOTICE_PERIOD&property_id=${propertyId}`, fetchAll);
  const [bedsState, setBedsState] = useState<{ scope: string; rows: OccupancyRow[]; error: string | null; loading: boolean }>({
    scope: "",
    rows: [],
    error: null,
    loading: false,
  });

  const activeRooms = (fw.data?.floors ?? []).flatMap((f) => f.rooms.filter((r) => r.is_active));
  const roomIdsKey = activeRooms.map((r) => r.id).sort().join(",");
  const scopeKey = `${propertyId}|${roomIdsKey}|${(activeRes.data ?? []).length}|${(noticeRes.data ?? []).length}`;

  useEffect(() => {
    if (!fw.data || activeRes.loading || noticeRes.loading) return;
    let alive = true;
    const living = [...(activeRes.data ?? []), ...(noticeRes.data ?? [])];
    const byBedId = new Map<string, Res>();
    for (const r of living) {
      if (r.bed_id) byBedId.set(r.bed_id, r);
    }

    (async () => {
      try {
        const roomBeds = await Promise.all(
          activeRooms.map(async (room) => ({
            room,
            beds: await api<BedItem[]>(`/beds/rooms/${room.id}/beds`).catch(() => [] as BedItem[]),
          })),
        );
        if (!alive) return;
        const seen = new Set<string>();
        const rows: OccupancyRow[] = [];
        for (const { room, beds } of roomBeds) {
          for (const b of beds) {
            if (b.is_deleted || b.is_active === false || seen.has(b.id)) continue;
            seen.add(b.id);
            const matched = byBedId.get(b.id) ?? (b.resident_id ? living.find((r) => r.id === b.resident_id) : undefined);
            const isOcc = !!matched || !!b.resident_id || (b.status ?? "").toUpperCase() === "OCCUPIED";
            rows.push({
              key: b.id,
              residentName: matched?.full_name || b.resident_name || "-",
              propertyName,
              roomNumber: room.room_number || "-",
              bedNumber: b.bed_number || "-",
              bedStatus: isOcc ? "Occupied" : (b.status ?? "AVAILABLE").toUpperCase() === "AVAILABLE" ? "Available" : pretty(b.status),
              monthlyRent: matched?.monthly_rent !== undefined ? Number(matched.monthly_rent) : null,
              deposit: matched?.security_deposit !== undefined ? Number(matched.security_deposit) : null,
              checkInDate: matched?.check_in_date ?? null,
              occupied: isOcc,
            });
          }
        }
        rows.sort((a, b) => a.roomNumber.localeCompare(b.roomNumber, undefined, { numeric: true }) || a.bedNumber.localeCompare(b.bedNumber, undefined, { numeric: true }));
        setBedsState({ scope: scopeKey, rows, error: null, loading: false });
      } catch (e) {
        if (alive) setBedsState({ scope: scopeKey, rows: [], error: (e as Error).message, loading: false });
      }
    })();

    return () => { alive = false; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey, fw.data, activeRes.loading, noticeRes.loading, propertyName]);

  const loading = fw.loading || activeRes.loading || noticeRes.loading || (!!fw.data && bedsState.scope !== scopeKey && !bedsState.error);
  const error = fw.error ?? activeRes.error ?? noticeRes.error ?? bedsState.error;
  const q = search.trim().toLowerCase();
  const rows = bedsState.rows.filter(
    (r) =>
      !q ||
      r.residentName.toLowerCase().includes(q) ||
      r.roomNumber.toLowerCase().includes(q) ||
      r.bedNumber.toLowerCase().includes(q) ||
      r.bedStatus.toLowerCase().includes(q),
  );

  if (loading) return <LoadingCards n={2} />;
  if (error) return <ErrorBox message={error} onRetry={() => { fw.reload(); activeRes.reload(); noticeRes.reload(); }} />;
  if (!rows.length) {
    return (
      <Empty
        icon={<Export size={36} color={color.ink} weight="light" />}
        title="No occupancy records"
        body={q ? "No rooms or beds matched your search." : "Add rooms and beds to populate the occupancy report."}
      />
    );
  }

  return (
    <Card style={{ paddingVertical: space(2), paddingHorizontal: 0 }}>
      <ScrollView horizontal showsHorizontalScrollIndicator contentContainerStyle={{ paddingHorizontal: space(3.5), flexGrow: 1 }}>
        <View style={{ flexGrow: 1 }}>
          <TableHeader cols={OCC} />
          {rows.map((r, idx) => (
            <View key={r.key} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
              <Text style={[type.label, { flex: 1, minWidth: OCC[0].width, color: r.residentName === "-" ? color.ink3 : color.ink }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.residentName}</Text>
              <Text style={[type.small, { width: OCC[1].width, color: color.ink2 }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.propertyName}</Text>
              <Text style={[type.small, { width: OCC[2].width, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.roomNumber}</Text>
              <Text style={[type.small, { width: OCC[3].width, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.bedNumber}</Text>
              <View style={{ width: OCC[4].width, alignItems: "center" }}>
                <View><Badge label={r.bedStatus} tone={r.occupied ? "ok" : "neutral"} /></View>
              </View>
              <Text style={[type.small, { width: OCC[5].width, color: color.ink, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.monthlyRent !== null ? rupees(r.monthlyRent) : "-"}</Text>
              <Text style={[type.small, { width: OCC[6].width, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.deposit !== null ? rupees(r.deposit) : "-"}</Text>
              <Text style={[type.small, { width: OCC[7].width, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{fmtDateDMY(r.checkInDate)}</Text>
            </View>
          ))}
        </View>
      </ScrollView>
    </Card>
  );
}

function PaymentTable({ propertyId, propertyName, search, modeFilter }: { propertyId: string; propertyName: string; search: string; modeFilter: string }) {
  const PAY = useScaledCols(PAY_COLS);
  const hist = usePaged<PayRow>(`/payments/history?property_id=${propertyId}&paged=true&page_size=200`);
  const pend = useData<{ items: PayRow[] }>(`/payments?property_id=${propertyId}&page_size=100`);
  const inv = useData<Invoice[]>(`/invoices?property_id=${propertyId}`);
  const activeRes = useData<Res[]>(`/residents?status=ACTIVE&property_id=${propertyId}`, fetchAll);
  const noticeRes = useData<Res[]>(`/residents?status=NOTICE_PERIOD&property_id=${propertyId}`, fetchAll);
  const outRes = useData<Res[]>(`/residents?status=CHECKED_OUT&property_id=${propertyId}`, fetchAll);

  const residents = [...(activeRes.data ?? []), ...(noticeRes.data ?? []), ...(outRes.data ?? [])];
  const findRes = buildLookup(residents);
  const invByNum = new Map<string, Invoice>();
  const dueByResidentMonth = new Map<string, number>();
  const dueByResident = new Map<string, number>();
  for (const i of inv.data ?? []) {
    if (i.invoice_number) invByNum.set(i.invoice_number, i);
    const bal = Math.max(0, Number(i.amount || 0) - Number(i.paid_amount || 0));
    const rKey = i.resident_id || (i.resident_name ?? "").trim().toLowerCase();
    if (rKey) {
      dueByResident.set(rKey, (dueByResident.get(rKey) ?? 0) + bal);
      if (i.billing_month) {
        const rmKey = `${rKey}|${i.billing_month}`;
        dueByResidentMonth.set(rmKey, (dueByResidentMonth.get(rmKey) ?? 0) + bal);
      }
    }
  }

  const byId = new Map<string, PayRow>();
  for (const p of hist.items) byId.set(p.id, p);
  for (const p of listOf<PayRow>(pend.data as never)) {
    if (!byId.has(p.id)) byId.set(p.id, p);
  }

  const q = search.trim().toLowerCase();
  const rows = Array.from(byId.values())
    .sort((a, b) => String(b.paid_at ?? b.created_at ?? "").localeCompare(String(a.paid_at ?? a.created_at ?? "")))
    .map((p) => {
      const res = findRes(p.resident_id, p.resident_name);
      const matchedInv = p.invoice_number ? invByNum.get(p.invoice_number) : undefined;
      const rKey = p.resident_id || res?.id || (p.resident_name ?? "").trim().toLowerCase();
      const month = p.billing_month || matchedInv?.billing_month || (p.paid_at ?? p.created_at ?? "").slice(0, 7);
      const due = matchedInv
        ? Math.max(0, Number(matchedInv.amount || 0) - Number(matchedInv.paid_amount || 0))
        : rKey && month && dueByResidentMonth.has(`${rKey}|${month}`)
        ? dueByResidentMonth.get(`${rKey}|${month}`)!
        : rKey && dueByResident.has(rKey)
        ? dueByResident.get(rKey)!
        : 0;
      const isSuccess = ["SUCCESS", "PAID"].includes((p.status ?? "").toUpperCase());
      return {
        id: p.id,
        residentName: p.resident_name || res?.full_name || "Resident",
        propertyName,
        roomNo: p.room_number || matchedInv?.room_number || res?.room_number || "-",
        mobileNo: res?.phone || "-",
        deposit: res?.security_deposit !== undefined ? Number(res.security_deposit) : null,
        monthlyRent: res?.monthly_rent !== undefined ? Number(res.monthly_rent) : null,
        paid: isSuccess ? Number(p.amount || 0) : 0,
        paymentType: nice(p.payment_mode) || "-",
        rawMode: (p.payment_mode ?? "").toUpperCase(),
        due,
        dateMonth: payDateAndMonth(p.paid_at ?? p.created_at, month),
        receiptNo: p.receipt_number || "-",
        status: p.status,
      };
    })
    .filter((r) => modeFilter === "ALL" || r.rawMode === modeFilter)
    .filter(
      (r) =>
        !q ||
        r.residentName.toLowerCase().includes(q) ||
        r.roomNo.toLowerCase().includes(q) ||
        r.mobileNo.toLowerCase().includes(q) ||
        r.receiptNo.toLowerCase().includes(q),
    );

  if (hist.loading || activeRes.loading) return <LoadingCards n={2} />;
  if (hist.error && !hist.isEmptyError) return <ErrorBox message={hist.error} onRetry={hist.reload} />;
  if (!rows.length) {
    return (
      <Empty
        icon={<Export size={36} color={color.ink} weight="light" />}
        title="No payment records"
        body={q || modeFilter !== "ALL" ? "No payments matched the current search or filter." : "Recorded payments for this property will appear here."}
      />
    );
  }

  return (
    <Card style={{ paddingVertical: space(2), paddingHorizontal: 0 }}>
      <ScrollView horizontal showsHorizontalScrollIndicator contentContainerStyle={{ paddingHorizontal: space(3.5), flexGrow: 1 }}>
        <View style={{ flexGrow: 1 }}>
          <TableHeader cols={PAY} />
          {rows.map((r, idx) => (
            <View key={r.id} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: idx ? 1 : 0, borderTopColor: color.line }}>
              <Text style={[type.label, { flex: 1, minWidth: PAY[0].width, color: color.ink }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.residentName}</Text>
              <Text style={[type.small, { width: PAY[1].width, color: color.ink2 }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.propertyName}</Text>
              <Text style={[type.small, { width: PAY[2].width, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.roomNo}</Text>
              <Text style={[type.small, { width: PAY[3].width, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.mobileNo}</Text>
              <Text style={[type.small, { width: PAY[4].width, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.deposit !== null ? rupees(r.deposit) : "-"}</Text>
              <Text style={[type.small, { width: PAY[5].width, color: color.ink, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.monthlyRent !== null ? rupees(r.monthlyRent) : "-"}</Text>
              <Text style={[type.small, { width: PAY[6].width, color: r.paid > 0 ? color.ok : color.ink3, fontWeight: "700", textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{rupees(r.paid)}</Text>
              <View style={{ width: PAY[7].width, alignItems: "center" }}>
                <View><Badge label={r.paymentType} tone={statusTone(r.status)} /></View>
              </View>
              <Text style={[type.small, { width: PAY[8].width, color: r.due > 0 ? color.bad : color.ink2, fontWeight: r.due > 0 ? "600" : "400", textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{rupees(r.due)}</Text>
              <Text style={[type.small, { width: PAY[9].width, color: color.ink2, textAlign: "center", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.dateMonth}</Text>
              <Text style={[type.small, { width: PAY[10].width, color: color.ink2, textAlign: "right", fontVariant: ["tabular-nums"] }]} numberOfLines={1} maxFontSizeMultiplier={MAX_FONT_SCALE}>{r.receiptNo}</Text>
            </View>
          ))}
        </View>
      </ScrollView>
      {hist.moreError ? <View style={{ padding: space(3) }}><ErrorBox message={hist.moreError} onRetry={hist.loadMore} /></View> : null}
      {hist.hasMore ? <View style={{ padding: space(3) }}><Button title={`Load older payments (${hist.items.length} of ${hist.total})`} variant="secondary" onPress={hist.loadMore} loading={hist.loadingMore} /></View> : null}
    </Card>
  );
}

export default function Reports() {
  const wide = useWide();
  const { props, current, setCurrent, loading: propsLoading } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const [section, setSection] = useState<"payments" | "occupancy">("payments");
  const [search, setSearch] = useState("");
  const [modeFilter, setModeFilter] = useState("ALL");
  const [error, setError] = useState<string | null>(null);

  const occ = useData<OccSummary>(current ? `/reports/occupancy?property_id=${current}` : null);
  const fin = useData<FinanceSummary>(current ? `/reports/finance?property_id=${current}&months=6` : null);

  const runExport = (p: string, f: string) =>
    downloadProtected(p, f, "text/csv").catch((e) => setError((e as Error).message));

  const propertyName = currentProp?.name ?? "";

  return (
    <Screen onRefresh={() => { occ.reload(); fin.reload(); }} refreshing={occ.refreshing || fin.refreshing}>
      <Header
        title="Reports"
        action={
          current ? (
            <Button
              title={section === "payments" ? "Payments CSV" : "Occupancy CSV"}
              variant="secondary"
              icon={<Export size={16} color={color.ink} />}
              onPress={() =>
                section === "payments"
                  ? runExport(`/reports/payments/export?property_id=${current}`, "payments_report.csv")
                  : runExport(`/reports/occupancy/export?property_id=${current}`, "occupancy_report.csv")
              }
            />
          ) : undefined
        }
      />

      <PropertyPicker
        props={props}
        value={current}
        onChange={setCurrent}
        variant="drawer"
        alwaysShow
        placeholder="Select PG"
        drawerTitle="Select PG"
      />

      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {propsLoading ? (
        <LoadingCards n={2} />
      ) : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to view payment and occupancy reports." />
      ) : (
        <>
          {/* Executive summary scoped to the selected PG */}
          <View style={{ backgroundColor: brandBlack, borderRadius: radius.lg, padding: space(4), marginBottom: space(4) }}>
            <View style={{ flexDirection: "row", flexWrap: "wrap", rowGap: space(3) }}>
              {[
                { label: "Total beds", value: occ.data ? String(occ.data.total_beds) : "-" },
                { label: "Occupied", value: occ.data ? String(occ.data.occupied_beds) : "-" },
                { label: "Available", value: occ.data ? String(occ.data.available_beds) : "-" },
                { label: "Occupancy", value: occ.data ? `${Math.round(occ.data.occupancy_rate_percent)}%` : "-", highlight: "#9fd9b8" },
                { label: "Collected", value: fin.data?.current ? rupees(fin.data.current.collected) : "-" },
                { label: "Still due", value: fin.data?.current ? rupees(fin.data.current.unpaid_now) : "-", highlight: (fin.data?.current?.unpaid_now ?? 0) > 0 ? "#ffb4ab" : undefined },
              ].map((st) => (
                <View key={st.label} style={{ width: wide ? "16.66%" : "33.33%", paddingRight: space(2) }}>
                  <Text style={{ fontSize: 19, lineHeight: 24, fontWeight: "700", color: st.highlight ?? onBrandBlack, fontVariant: ["tabular-nums"] }} numberOfLines={1} adjustsFontSizeToFit>
                    {st.value}
                  </Text>
                  <Text style={[type.small, { color: "#ffffffb8" }]} numberOfLines={1}>{st.label}</Text>
                </View>
              ))}
            </View>
          </View>

          <AccountantExport current={current} propertyName={propertyName} many={props.length > 1} onError={setError} />

          <View style={{ flexDirection: wide ? "row" : "column", justifyContent: "space-between", alignItems: wide ? "center" : "stretch", gap: space(3), marginBottom: space(3) }}>
            <Segmented
              value={section}
              onChange={(v) => { setSection(v); setSearch(""); }}
              options={[
                { value: "payments", label: "Payment Report" },
                { value: "occupancy", label: "Occupancy Report" },
              ]}
            />
            <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(3.5), minHeight: 42, flex: wide ? 1 : undefined, maxWidth: wide ? 360 : undefined }}>
              <MagnifyingGlass size={17} color={color.ink3} />
              <TextInput
                value={search}
                onChangeText={setSearch}
                placeholder={section === "payments" ? "Search resident, room, mobile, receipt" : "Search resident, room, bed, status"}
                placeholderTextColor={color.ink3}
                style={{ flex: 1, fontSize: 14, color: color.ink }}
              />
              {search ? (
                <Pressable onPress={() => setSearch("")} hitSlop={8} accessibilityLabel="Clear search">
                  <X size={15} color={color.ink3} weight="bold" />
                </Pressable>
              ) : null}
            </View>
          </View>

          {section === "payments" ? (
            <View style={{ gap: space(3) }}>
              <Segmented
                value={modeFilter}
                onChange={setModeFilter}
                options={[
                  { value: "ALL", label: "All modes" },
                  { value: "UPI", label: "UPI" },
                  { value: "CASH", label: "Cash" },
                  { value: "BANK_TRANSFER", label: "Bank" },
                ]}
              />
              <PaymentTable key={`pay-${current}`} propertyId={current} propertyName={propertyName} search={search} modeFilter={modeFilter} />
            </View>
          ) : (
            <OccupancyTable key={`occ-${current}`} propertyId={current} propertyName={propertyName} search={search} />
          )}
        </>
      )}
    </Screen>
  );
}
