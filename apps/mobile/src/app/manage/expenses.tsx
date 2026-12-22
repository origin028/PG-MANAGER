import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { CaretLeft, CaretRight, Plus, Receipt } from "phosphor-react-native";
import { Header, NoPropertyState, PropertyPicker, SmallButton, confirmAction, money, nice } from "@/components/kit";
import { Body, Button, Card, Choice, Empty, ErrorBox, Field, LoadingCards, Screen, StatStrip } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, localToday, monthName } from "@/lib/dates";
import { newFormKey } from "@/lib/form-key";
import { useProperties } from "@/lib/owner";
import { color, radius, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Expense = { id: string; property_id: string; category: string; title: string; amount: number; method: string; date: string; notes?: string | null };
type List = { expenses: Expense[]; total_amount: number; count: number };
type Form = { id?: string; title: string; amount: string; category: string; method: string; date: string; notes: string; key: string };

const CATEGORIES = ["GROCERIES", "UTILITIES", "MAINTENANCE", "SALARY", "RENT_TO_OWNER", "INTERNET", "OTHER"];
const METHODS = ["UPI", "CASH", "BANK_TRANSFER", "CARD", "OTHER"];
const LABEL: Record<string, string> = { RENT_TO_OWNER: "Rent to landlord" };

const shift = (m: string, by: number) => {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(y, mo - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};
const lastDay = (m: string) => {
  const [y, mo] = m.split("-").map(Number);
  return `${m}-${String(new Date(y, mo, 0).getDate()).padStart(2, "0")}`;
};
const validDate = (d: string) => /^\d{4}-\d{2}-\d{2}$/.test(d) && !Number.isNaN(new Date(`${d}T00:00:00`).getTime());

export default function Expenses() {
  const { props, current, setCurrent, loading: propsLoading } = useProperties();
  const thisMonth = localToday().slice(0, 7);
  const [month, setMonth] = useState(thisMonth);
  const list = useData<List>(current ? `/expenses?property_id=${current}&date_from=${month}-01&date_to=${lastDay(month)}` : null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const blank = (): Form => ({ title: "", amount: "", category: "GROCERIES", method: "UPI", date: localToday(), notes: "", key: newFormKey() });
  const edit = (e: Expense): Form => ({ id: e.id, title: e.title, amount: String(e.amount), category: e.category, method: e.method, date: e.date, notes: e.notes ?? "", key: newFormKey() });

  async function run(fn: () => Promise<unknown>) {
    setBusy(true); setError(null);
    try { await fn(); list.reload(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const save = () => form && current && run(async () => {
    const body = { title: form.title.trim(), amount: Number(form.amount), category: form.category, method: form.method, date: form.date, notes: form.notes.trim() || null };
    if (form.id) await api(`/expenses/${form.id}`, { method: "PATCH", json: body });
    else await api("/expenses", { method: "POST", json: { ...body, property_id: current, idempotency_key: form.key } });
    setForm(null);
  });
  const remove = (e: Expense) => confirmAction("Delete expense?", `${e.title}, ${rupees(e.amount)}`, "Delete", () => run(async () => {
    await api(`/expenses/${e.id}`, { method: "DELETE" });
    setForm(null);
  }));

  const ok = !!form && form.title.trim().length > 0 && Number(form.amount) > 0 && validDate(form.date);
  const items = list.data?.expenses ?? [];

  return (
    <Screen onRefresh={list.reload} refreshing={list.refreshing}>
      <Header title="Expenses" sub="What the PG spends: groceries, bills, salaries, repairs."
        action={!form && current ? <SmallButton label="Add" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => setForm(blank())} /> : undefined} />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {propsLoading ? <LoadingCards n={2} /> : !current ? <NoPropertyState /> : (
        <>
          {form ? (
            <Card style={{ marginBottom: space(4) }}>
              <Text style={[type.h2, { color: color.ink, fontSize: 18, marginBottom: space(3) }]}>{form.id ? "Edit expense" : "New expense"}</Text>
              <Field label="What for" value={form.title} onChangeText={(t) => setForm({ ...form, title: t })} placeholder="Vegetables for the week" maxLength={200} />
              <Field label="Amount (₹)" value={form.amount} onChangeText={(t) => setForm({ ...form, amount: money(t) })} keyboardType="decimal-pad" />
              <Text style={[type.label, { color: color.ink2, marginBottom: space(2) }]}>Category</Text>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2), marginBottom: space(4) }}>
                {CATEGORIES.map((c) => <Choice key={c} label={LABEL[c] ?? nice(c)} on={form.category === c} onPress={() => setForm({ ...form, category: c })} />)}
              </View>
              <Text style={[type.label, { color: color.ink2, marginBottom: space(2) }]}>Paid by</Text>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2), marginBottom: space(4) }}>
                {METHODS.map((m) => <Choice key={m} label={nice(m)} on={form.method === m} onPress={() => setForm({ ...form, method: m })} />)}
              </View>
              <Field label="Date (YYYY-MM-DD)" value={form.date} onChangeText={(t) => setForm({ ...form, date: t.replace(/[^\d-]/g, "").slice(0, 10) })}
                error={form.date && !validDate(form.date) ? "Use the form 2026-12-23." : null} />
              <Field label="Notes (optional)" value={form.notes} onChangeText={(t) => setForm({ ...form, notes: t })} multiline maxLength={1000} />
              <Button title={form.id ? "Save changes" : "Save expense"} onPress={save} loading={busy} disabled={!ok} />
              {form.id ? <Button title="Delete" variant="ghost" onPress={() => { const e = items.find((x) => x.id === form.id); if (e) remove(e); }} /> : null}
              <Button title="Cancel" variant="ghost" onPress={() => setForm(null)} />
            </Card>
          ) : null}

          <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, padding: 2, alignSelf: "flex-start", marginBottom: space(3) }}>
            <Pressable onPress={() => setMonth(shift(month, -1))} hitSlop={8} accessibilityLabel="Previous month" style={{ padding: space(2) }}><CaretLeft size={18} color={color.ink} /></Pressable>
            <Text style={[type.label, { color: color.ink, minWidth: 140, textAlign: "center" }]}>{monthName(month)}</Text>
            <Pressable onPress={() => month < thisMonth && setMonth(shift(month, 1))} hitSlop={8} accessibilityLabel="Next month" style={{ padding: space(2), opacity: month < thisMonth ? 1 : 0.3 }}><CaretRight size={18} color={color.ink} /></Pressable>
          </View>

          {list.loading ? <LoadingCards n={2} /> : list.error && !list.isEmptyError ? <ErrorBox message={list.error} onRetry={list.reload} /> : items.length ? (
            <>
              <StatStrip items={[{ label: "Spent", value: rupees(list.data?.total_amount ?? 0) }, { label: "Entries", value: list.data?.count ?? items.length }]} />
              <Card style={{ marginTop: space(3), paddingVertical: space(1) }}>
                {items.map((e, i) => (
                  <Pressable key={e.id} onPress={() => setForm(edit(e))} accessibilityRole="button"
                    style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
                    <View style={{ flex: 1, gap: 2 }}>
                      <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{e.title}</Text>
                      <Body muted style={{ fontSize: 13 }}>{[LABEL[e.category] ?? nice(e.category), nice(e.method), fmtDate(e.date)].join(", ")}</Body>
                    </View>
                    <Text style={[type.label, { color: color.ink }]}>{rupees(e.amount)}</Text>
                  </Pressable>
                ))}
              </Card>
            </>
          ) : <Empty icon={<Receipt size={36} color={color.ink} weight="light" />} title="No expenses this month" body="Record what the PG spends to see profit in Finance and Reports." />}
        </>
      )}
    </Screen>
  );
}
