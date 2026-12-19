import { useCallback, useEffect, useState } from "react";
import { Text, View } from "react-native";
import { Crown, Moon, SignOut, Sun } from "phosphor-react-native";
import { Header, confirmAction, digits } from "@/components/kit";
import { Body, Button, Card, ErrorBox, Field, H2, Screen } from "@/components/ui";
import { api, keepSession } from "@/lib/api";
import { useSession } from "@/lib/session";
import { useTheme } from "@/lib/theme-context";
import { color, radius, space, type } from "@/lib/theme";

type Company = { name: string; email?: string; phone?: string; address?: string; tax_id?: string; kyc_deadline_days?: number };

export default function Settings() {
  const { me, signOut } = useSession();
  const { mode, toggle } = useTheme();
  const [c, setC] = useState<Company | null>(null);
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => { api<Company>("/settings/company").then((d) => { setC(d); setLoadError(null); }).catch((e) => setLoadError((e as Error).message)); }, []);
  useEffect(load, [load]);

  async function run(fn: () => Promise<unknown>, done: string) {
    setBusy(true); setError(null); setNotice(null);
    try { await fn(); setNotice(done); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const saveCompany = () => c && run(() => api("/settings/company", { method: "PATCH", json: { ...c, phone: c.phone ? digits(c.phone) : null } }), "Company details saved.");
  const savePw = () => run(async () => { await keepSession(await api("/auth/change-password", { method: "POST", json: pw })); setPw({ current_password: "", new_password: "" }); }, "Password changed.");

  return (
    <Screen>
      <Header title="Settings" sub={me?.email} />
      {notice ? <Card tone="cream" style={{ marginBottom: space(3) }}><Body>{notice}</Body></Card> : null}
      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}
      <H2 style={{ marginTop: 0 }}>Company</H2>
      {c ? (
        <Card>
          {/* Business name and address now live per-property under Properties. */}
          <Field label="Email" value={c.email ?? ""} onChangeText={(t) => setC({ ...c, email: t })} autoCapitalize="none" keyboardType="email-address" />
          <Field label="Phone" value={c.phone ?? ""} onChangeText={(t) => setC({ ...c, phone: t })} keyboardType="phone-pad" />
          <Field label="GSTIN (optional)" value={c.tax_id ?? ""} onChangeText={(t) => setC({ ...c, tax_id: t.toUpperCase() })} autoCapitalize="characters" />
          <Field label="Days a new resident gets to finish KYC" value={String(c.kyc_deadline_days ?? "")} onChangeText={(t) => setC({ ...c, kyc_deadline_days: Number(digits(t).slice(0, 2)) || undefined })} keyboardType="number-pad"
            hint="If their KYC isn't verified by then, their app access pauses automatically. 1 to 60 days." />
          <Button title="Save company details" onPress={saveCompany} loading={busy} disabled={!c.name?.trim() || !c.kyc_deadline_days || c.kyc_deadline_days > 60} />
        </Card>
      ) : loadError ? <ErrorBox message={loadError} onRetry={load} /> : null}

      <H2>Subscription plan</H2>
      <Card style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
        <View style={{ width: 44, height: 44, borderRadius: radius.md, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
          <Crown size={22} color={color.ink} weight="fill" />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>Standard plan</Text>
          <Body muted style={{ fontSize: 13 }}>Contact us to change your plan.</Body>
        </View>
      </Card>

      <H2>Appearance</H2>
      <Card onPress={toggle} style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
        {mode === "dark" ? <Moon size={20} color={color.ink} /> : <Sun size={20} color={color.ink} />}
        <Text style={[type.label, { color: color.ink, flex: 1 }]}>{mode === "dark" ? "Dark" : "Light"}</Text>
        <Text style={[type.label, { color: color.accent }]}>Switch to {mode === "dark" ? "light" : "dark"}</Text>
      </Card>

      <H2>Change password</H2>
      <Card>
        <Field label="Current password" value={pw.current_password} onChangeText={(t) => setPw({ ...pw, current_password: t })} secureTextEntry />
        <Field label="New password" value={pw.new_password} onChangeText={(t) => setPw({ ...pw, new_password: t })} secureTextEntry hint="At least 10 characters. Not your name, email, phone number or the PG's name." />
        <Button title="Change password" onPress={savePw} loading={busy} disabled={!pw.current_password || pw.new_password.length < 10} />
      </Card>
      <Button title="Sign out" variant="danger" icon={<SignOut size={18} color={color.bad} />} onPress={() => confirmAction("Sign out?", "", "Sign out", signOut)} style={{ marginTop: space(8) }} />
    </Screen>
  );
}
