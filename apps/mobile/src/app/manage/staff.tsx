import { useState } from "react";
import { Text, View } from "react-native";
import { IdentificationBadge, Plus } from "phosphor-react-native";
import { Header, ListRow, PropertyPicker, SmallButton, confirmAction, digits, nice, wholeRupees } from "@/components/kit";
import { Badge, Button, Card, Empty, ErrorBox, Field, LoadingCards, Screen, Segmented } from "@/components/ui";
import { api } from "@/lib/api";
import { localToday } from "@/lib/dates";
import { useProperties } from "@/lib/owner";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type S = { id: string; name: string; role: string; phone: string; email?: string; salary: number; joining_date?: string; is_active: boolean; property_id?: string; property_name?: string };
type Form = { id?: string; name: string; role: string; customRole: string; phone: string; salary: string; joining_date: string; property_id: string };
const PREDEFINED_ROLES = ["WARDEN", "COOK", "HOUSEKEEPING", "SECURITY", "MAINTENANCE", "MANAGER"];
const ROLES = [...PREDEFINED_ROLES, "OTHER"];

/** Staff register (people on payroll). */
export default function Staff() {
  const { props, current } = useProperties();
  const all = useData<S[]>("/staff");
  const list = { ...all, data: all.data?.filter((s) => s.is_active) ?? null };
  const [f, setF] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (!f) return;
    const finalRole = f.role === "OTHER" ? f.customRole.trim().toUpperCase() : f.role;
    if (f.role === "OTHER" && finalRole.length < 2) {
      setError("Please enter a custom role (at least 2 characters).");
      return;
    }
    setBusy(true); setError(null);
    const { id, customRole: _customRole, ...rest } = f;
    void _customRole;
    const body = {
      ...rest,
      role: finalRole,
      phone: digits(rest.phone).slice(-10),
      salary: Number(rest.salary || 0),
      joining_date: rest.joining_date || null,
      property_id: rest.property_id || current,
    };
    try { await api(id ? `/staff/${id}` : "/staff", { method: id ? "PATCH" : "POST", json: body }); setF(null); list.reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const remove = (s: S) => confirmAction(`Remove ${s.name}?`, "They will be removed from your staff list.", "Remove", async () => {
    try { await api(`/staff/${s.id}`, { method: "DELETE" }); setF(null); list.reload(); } catch (e) { setError((e as Error).message); }
  });
  const set = (k: keyof Form) => (v: string) => f && setF({ ...f, [k]: v });
  const total = (list.data ?? []).filter((s) => s.is_active).reduce((a, s) => a + Number(s.salary || 0), 0);
  const openEdit = (s: S) => {
    const upper = (s.role ?? "").trim().toUpperCase();
    const isPredefined = PREDEFINED_ROLES.includes(upper);
    setError(null);
    setF({
      id: s.id,
      name: s.name,
      role: isPredefined ? upper : "OTHER",
      customRole: isPredefined ? "" : upper === "OTHER" ? "" : nice(s.role),
      phone: s.phone,
      salary: String(s.salary ?? ""),
      joining_date: s.joining_date ?? "",
      property_id: s.property_id ?? current ?? "",
    });
  };

  const invalidCustomRole = !!f && f.role === "OTHER" && f.customRole.trim().length < 2;

  return (
    <Screen onRefresh={list.reload} refreshing={list.refreshing}>
      <Header title="Staff" sub={list.data?.length ? `Monthly salaries ${rupees(total)}` : undefined}
        action={!f ? <SmallButton label="Add" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => { setError(null); setF({ name: "", role: "HOUSEKEEPING", customRole: "", phone: "", salary: "", joining_date: localToday(), property_id: current ?? "" }); }} /> : undefined} />
      {f ? (
        <Card style={{ marginBottom: space(4) }}>
          <Text style={[type.h2, { color: color.ink, marginBottom: space(4) }]}>{f.id ? "Edit staff" : "New staff member"}</Text>
          <Field label="Name" value={f.name} onChangeText={set("name")} />
          <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Role</Text>
          <Segmented value={f.role} onChange={(v) => setF({ ...f, role: v })} options={ROLES.map((r) => ({ value: r, label: nice(r) }))} />
          <View style={{ height: space(4) }} />
          {f.role === "OTHER" ? (
            <Field
              label="Custom role"
              value={f.customRole}
              onChangeText={set("customRole")}
              placeholder="e.g. Electrician, Driver, Caretaker"
              maxLength={50}
              error={f.customRole.length > 0 && f.customRole.trim().length < 2 ? "Enter at least 2 characters." : null}
              hint="Saved as this staff member's role."
            />
          ) : null}
          <Field label="Mobile" value={f.phone} onChangeText={set("phone")} keyboardType="phone-pad" />
          <Field label="Monthly salary (₹)" value={f.salary} onChangeText={(t) => set("salary")(wholeRupees(t))} keyboardType="number-pad" />
          <Field label="Joining date" value={f.joining_date} onChangeText={set("joining_date")} placeholder="YYYY-MM-DD" />
          {props.length > 1 ? <><Text style={[type.label, { color: color.ink, marginBottom: space(1.5) }]}>Works at</Text><PropertyPicker props={props} value={f.property_id} onChange={set("property_id")} /></> : null}
          {error ? <ErrorBox message={error} /> : null}
          <Button title={f.id ? "Save" : "Add staff"} onPress={save} loading={busy} disabled={f.name.trim().length < 2 || digits(f.phone).length < 10 || invalidCustomRole} />
          {f.id ? <Button title="Remove from staff" variant="danger" onPress={() => remove(list.data!.find((s) => s.id === f.id)!)} style={{ marginTop: space(2) }} /> : null}
          <Button title="Cancel" variant="ghost" onPress={() => setF(null)} />
        </Card>
      ) : null}
      {list.loading ? <LoadingCards n={2} /> : all.error && !all.isEmptyError ? <ErrorBox message={all.error} onRetry={all.reload} /> : list.data?.length ? (
        <Card style={{ paddingVertical: space(1) }}>
          {list.data.map((s) => (
            <ListRow key={s.id} leading={<IdentificationBadge size={24} color={color.ink} weight="light" />} title={s.name} sub={`${nice(s.role)}, ${s.phone}, ${rupees(s.salary)} a month`}
              right={!s.is_active ? <Badge label="Inactive" /> : undefined}
              onPress={() => openEdit(s)} />
          ))}
        </Card>
      ) : !f ? <Empty icon={<IdentificationBadge size={36} color={color.ink} weight="light" />} title="No staff added" body="Add your cook, warden and housekeeping team." action={<Button title="Add staff" onPress={() => { setError(null); setF({ name: "", role: "HOUSEKEEPING", customRole: "", phone: "", salary: "", joining_date: localToday(), property_id: current ?? "" }); }} />} /> : null}
    </Screen>
  );
}
