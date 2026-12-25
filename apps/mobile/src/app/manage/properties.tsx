import { useEffect, useState } from "react";
import { BackHandler, Text, View } from "react-native";
import { Buildings, Plus } from "phosphor-react-native";
import { Divider, Header, ListRow, SmallButton, confirmAction, digits, nice } from "@/components/kit";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, LoadingCards, Row, Screen, Segmented } from "@/components/ui";
import { api } from "@/lib/api";
import { listOf, reloadProperties } from "@/lib/owner";
import { color, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type P = { id: string; name: string; code?: string; city?: string; property_type?: string; is_active?: boolean };
type CompanyInfo = { name?: string | null; phone?: string | null; email?: string | null };
type StaffMember = { id: string; name: string; role: string; phone?: string | null; email?: string | null; is_active: boolean; property_id?: string | null };
type Form = { id?: string; name: string; code: string; property_type: string; address_line1: string; city: string; state: string; pincode: string; contact_phone: string; contact_email: string; total_floors: string };
const blank: Form = { name: "", code: "", property_type: "CO_LIVING", address_line1: "", city: "Bengaluru", state: "Karnataka", pincode: "", contact_phone: "", contact_email: "", total_floors: "3" };
const TYPES = [{ value: "CO_LIVING", label: "Co-living" }, { value: "GIRLS", label: "Women only" }, { value: "MENS", label: "Men only" }];

export default function Properties() {
  const list = useData<P[]>("/properties");
  const company = useData<CompanyInfo>("/settings/company");
  const staff = useData<StaffMember[]>("/staff");
  const [f, setF] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function edit(p: P) {
    setError(null);
    try {
      const d = await api<Record<string, unknown>>(`/properties/${p.id}`);
      setF({ id: p.id, name: String(d.name ?? ""), code: String(d.code ?? ""), property_type: String(d.property_type ?? "CO_LIVING"), address_line1: String(d.address_line1 ?? ""), city: String(d.city ?? ""), state: String(d.state ?? ""), pincode: String(d.pincode ?? ""), contact_phone: String(d.contact_phone ?? ""), contact_email: String(d.contact_email ?? ""), total_floors: String(d.total_floors ?? "1") });
    } catch (e) { setError((e as Error).message); }
  }
  async function save() {
    if (!f) return;
    setBusy(true); setError(null);
    const { id, ...rest } = f;
    const body = { ...rest, code: rest.code.trim().toUpperCase(), total_floors: Number(rest.total_floors || 1), contact_phone: digits(rest.contact_phone) || null, contact_email: rest.contact_email.trim() || null };
    try {
      await api(id ? `/properties/${id}` : "/properties", { method: id ? "PATCH" : "POST", json: body });
      setF(null); list.reload(); reloadProperties();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const set = (k: keyof Form) => (v: string) => f && setF({ ...f, [k]: v });
  const closeDetails = () => { setF(null); setError(null); };

  useEffect(() => {
    if (!f) return;
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      setF(null);
      setError(null);
      return true;
    });
    return () => sub.remove();
  }, [f]);

  const owner = company.data;
  const hasOwnerInfo = !!(owner?.name?.trim() || owner?.phone?.trim() || owner?.email?.trim());
  const propertyManagers = f?.id
    ? (staff.data ?? []).filter(
        (s) =>
          s.is_active &&
          ["MANAGER", "PROPERTY_MANAGER"].includes((s.role ?? "").toUpperCase()) &&
          (s.property_id === f.id || !s.property_id),
      )
    : [];
  // Prefer managers specifically assigned to this property; fall back to company-wide managers clearly labeled.
  const specificManagers = propertyManagers.filter((m) => m.property_id === f?.id);
  const managersToShow = specificManagers.length ? specificManagers : propertyManagers;

  return (
    <Screen onRefresh={() => { list.reload(); company.reload(); staff.reload(); }} refreshing={list.refreshing}>
      <Header
        title={f ? (f.id ? "Property details" : "New property") : "Properties"}
        onBack={f ? closeDetails : undefined}
        action={!f ? <SmallButton label="Add" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => setF({ ...blank })} /> : undefined}
      />
      {f?.id ? (
        <Card style={{ marginBottom: space(4), gap: space(2) }}>
          <Text style={[type.h2, { color: color.ink }]}>Owner & property manager</Text>

          <Text style={[type.label, { color: color.ink2, marginTop: space(1) }]}>Owner contact details</Text>
          {company.loading ? (
            <Body muted>Loading owner details...</Body>
          ) : company.error ? (
            <Body muted>Unable to load owner details.</Body>
          ) : hasOwnerInfo ? (
            <View>
              <Row label="Owner name" value={owner?.name?.trim() || "Not provided"} />
              <Divider />
              <Row label="Phone" value={owner?.phone?.trim() || "Not provided"} />
              <Divider />
              <Row label="Email" value={owner?.email?.trim() || "Not provided"} />
            </View>
          ) : (
            <Body muted>Owner contact details have not been added yet.</Body>
          )}

          <Divider />

          <Text style={[type.label, { color: color.ink2, marginTop: space(1) }]}>Property manager details</Text>
          {staff.loading ? (
            <Body muted>Loading manager details...</Body>
          ) : staff.error ? (
            <Body muted>Unable to load property manager details.</Body>
          ) : managersToShow.length ? (
            <View style={{ gap: space(2) }}>
              {managersToShow.map((m, i) => (
                <View key={m.id}>
                  {i ? <Divider /> : null}
                  <Row label="Manager name" value={m.name + (!m.property_id ? " (All PGs)" : "")} />
                  <Row label="Role" value={nice(m.role)} />
                  <Row label="Phone" value={m.phone?.trim() || "Not provided"} />
                  {m.email?.trim() ? <Row label="Email" value={m.email.trim()} /> : null}
                </View>
              ))}
            </View>
          ) : (
            <Body muted>No property manager is assigned to this property yet.</Body>
          )}
        </Card>
      ) : null}
      {f ? (
        <Card style={{ marginBottom: space(4) }}>
          <Text style={[type.h2, { color: color.ink, marginBottom: space(4) }]}>{f.id ? "Edit property" : "New property"}</Text>
          <Field label="Name" value={f.name} onChangeText={set("name")} placeholder="Smart Group Grand PG" />
          <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Type</Text>
          <Segmented value={f.property_type} onChange={set("property_type")} options={TYPES} />
          <View style={{ height: space(4) }} />
          <Field label="Address" value={f.address_line1} onChangeText={set("address_line1")} />
          <Field label="City" value={f.city} onChangeText={set("city")} />
          <Field label="State" value={f.state} onChangeText={set("state")} />
          <Field label="PIN code" value={f.pincode} onChangeText={(t) => set("pincode")(digits(t).slice(0, 6))} keyboardType="number-pad" />
          <Field label="Floors" value={f.total_floors} onChangeText={(t) => set("total_floors")(digits(t))} keyboardType="number-pad" />
          <Field label="Contact mobile" value={f.contact_phone} onChangeText={set("contact_phone")} keyboardType="phone-pad" />
          <Field label="Contact email" value={f.contact_email} onChangeText={set("contact_email")} autoCapitalize="none" keyboardType="email-address" />
          {error ? <ErrorBox message={error} /> : null}
          <Button title={f.id ? "Save changes" : "Create property"} onPress={save} loading={busy} disabled={!f.name.trim() || !f.address_line1.trim() || f.pincode.length !== 6} />
          {f.id ? (
            <Button title="Deactivate property" variant="danger" style={{ marginTop: space(2) }} onPress={() => confirmAction("Deactivate this property?", "Only possible when nobody lives there. Its records are kept.", "Deactivate", async () => {
              setBusy(true); setError(null);
              try { await api(`/properties/${f.id}`, { method: "DELETE" }); setF(null); list.reload(); reloadProperties(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
            })} />
          ) : null}
          <Button title="Cancel" variant="ghost" onPress={closeDetails} />
        </Card>
      ) : null}
      {list.loading ? <LoadingCards n={2} /> : list.error && !list.isEmptyError ? <ErrorBox message={list.error} onRetry={list.reload} /> : listOf(list.data as never).length ? (
        <Card style={{ paddingVertical: space(1) }}>
          {listOf<P>(list.data as never).map((p) => (
            <ListRow key={p.id} leading={<Buildings size={24} color={color.ink} weight="light" />} title={p.name} sub={[p.code, p.city, nice(p.property_type)].filter(Boolean).join(", ")}
              right={p.is_active === false ? <Badge label="Inactive" /> : undefined} onPress={() => edit(p)} />
          ))}
        </Card>
      ) : !f ? <Empty icon={<Buildings size={36} color={color.ink} weight="light" />} title="No properties yet" body="Add your first PG property to start setting up rooms and residents." action={<Button title="Add property" onPress={() => setF({ ...blank })} />} /> : null}
    </Screen>
  );
}
