import { useState } from "react";
import { View } from "react-native";
import { Export } from "phosphor-react-native";
import { PropertyPicker, Divider, Header, NoPropertyState } from "@/components/kit";
import { Body, Button, Card, Empty, ErrorBox, H2, LoadingCards, Row, Screen } from "@/components/ui";
import { downloadProtected } from "@/lib/download";
import { useProperties } from "@/lib/owner";
import { color, rupees, space } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Occ = { total_beds: number; occupied_beds: number; available_beds: number; occupancy_rate_percent: number };
type Fin = { gross_collections: number; total_expenses: number; net_operating_profit: number; pending_rent: number; collections_by_mode: Record<string, number>; payment_count: number; expense_count: number };

export default function Reports() {
  const { props, current, setCurrent, loading: propsLoading } = useProperties();
  const occ = useData<Occ>(current ? `/reports/occupancy?property_id=${current}` : null);
  const fin = useData<Fin>("/reports/financial");
  const [error, setError] = useState<string | null>(null);
  const run = (p: string, f: string) => downloadProtected(p, f, "text/csv").catch((e) => setError((e as Error).message));

  return (
    <Screen onRefresh={() => { occ.reload(); fin.reload(); }} refreshing={fin.refreshing}>
      <Header title="Reports" />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {error ? <ErrorBox message={error} /> : null}
      {propsLoading ? <LoadingCards n={2} /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to view occupancy and financial reports." />
      ) : (
        <>
          <H2 style={{ marginTop: 0 }}>Occupancy</H2>
          {occ.loading ? <LoadingCards n={1} /> : occ.error && !occ.isEmptyError ? <ErrorBox message={occ.error} onRetry={occ.reload} /> : occ.data ? (
            <Card style={{ paddingVertical: space(2) }}>
              <Row label="Beds" value={String(occ.data.total_beds)} /><Divider />
              <Row label="Occupied" value={String(occ.data.occupied_beds)} /><Divider />
              <Row label="Free" value={String(occ.data.available_beds)} /><Divider />
              <Row label="Occupancy" value={`${Math.round(occ.data.occupancy_rate_percent)}%`} />
            </Card>
          ) : <Empty icon={<Export size={36} color={color.ink} weight="light" />} title="No occupancy data yet" body="Add rooms and beds to see occupancy numbers here." />}
          {/* These totals cover the whole business, whichever PG is picked above. */}
          <H2>{props.length > 1 ? "Money, all PGs" : "Money"}</H2>
          {fin.loading ? <LoadingCards n={1} /> : fin.error && !fin.isEmptyError ? <ErrorBox message={fin.error} onRetry={fin.reload} /> : fin.data ? (
            <Card style={{ paddingVertical: space(2) }}>
              <Row label="Collected" value={rupees(fin.data.gross_collections)} /><Divider />
              {Object.entries(fin.data.collections_by_mode ?? {}).map(([m, v]) => <Row key={m} label={`Paid by ${m === "UPI" ? "UPI" : m.charAt(0) + m.slice(1).toLowerCase().replace("_", " ")}`} value={rupees(v)} />)}
              {fin.data.total_expenses > 0 ? <>
                <Row label="Spent" value={rupees(fin.data.total_expenses)} /><Divider />
                <Row label="Profit" value={rupees(fin.data.net_operating_profit)} /><Divider />
              </> : null}
              <Row label="Rent pending" value={rupees(fin.data.pending_rent)} />
              {fin.data.total_expenses > 0 ? null : <Body muted style={{ fontSize: 13, paddingVertical: space(2) }}>No expenses recorded yet. Add them under More, Expenses to see profit.</Body>}
            </Card>
          ) : <Empty icon={<Export size={36} color={color.ink} weight="light" />} title="No financial data yet" body="Recorded payments and expenses appear in this summary." />}
          <H2>Export to Excel</H2>
          <Body muted style={{ marginBottom: space(3) }}>CSV files open in Excel and Google Sheets.</Body>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
            <Button title="Payments (CSV)" variant="secondary" icon={<Export size={18} color={color.ink} />} onPress={() => run(`/reports/payments/export${current ? `?property_id=${current}` : ""}`, "payments.csv")} />
            {current ? <Button title="Occupancy (CSV)" variant="secondary" icon={<Export size={18} color={color.ink} />} onPress={() => run(`/reports/occupancy/export?property_id=${current}`, "occupancy.csv")} /> : null}
          </View>
        </>
      )}
    </Screen>
  );
}
