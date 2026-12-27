/** Change password and "sign out other devices", the same for residents and owners. Both keep this device
 * signed in: the server ends every session and hands back fresh tokens for this one. */
import { useState } from "react";
import { View } from "react-native";
import { confirmAction } from "@/components/kit";
import { Body, Button, Card, ErrorBox, Field, H2 } from "@/components/ui";
import { api, keepSession } from "@/lib/api";
import { tEn, useI18n } from "@/lib/i18n";
import { color, space } from "@/lib/theme";

/** `staff`: owner and kitchen logins need 10 characters (password_policy.STAFF_MIN_LENGTH), residents 8. */
export function AccountSecurity({ staff = false }: { staff?: boolean }) {
  const min = staff ? 10 : 8;
  // Residents see their chosen language; owner and staff screens stay English.
  const { t: tr } = useI18n();
  const t = staff ? tEn : tr;
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [busy, setBusy] = useState<"pw" | "out" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function run(kind: "pw" | "out", fn: () => Promise<void>, done: string) {
    setBusy(kind); setError(null); setNotice(null);
    try { await fn(); setNotice(done); } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  }
  const changePassword = () => run("pw", async () => {
    await keepSession(await api("/auth/change-password", { method: "POST", json: pw }));
    setPw({ current_password: "", new_password: "" });
  }, t("sec.changed"));
  const signOutOthers = () => run("out", async () => {
    await keepSession(await api("/auth/sign-out-everywhere", { method: "POST" }));
  }, t("sec.othersOut"));

  return (
    <>
      <H2>{t("sec.title")}</H2>
      <Card style={{ gap: space(1) }}>
        {notice ? <Body style={{ color: color.ok, marginBottom: space(2) }}>{notice}</Body> : null}
        {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}
        <Field label={t("sec.current")} value={pw.current_password} onChangeText={(t) => setPw({ ...pw, current_password: t })} secureTextEntry autoComplete="current-password" />
        <Field label={t("common.newPassword")} value={pw.new_password} onChangeText={(t) => setPw({ ...pw, new_password: t })} secureTextEntry autoComplete="new-password"
          hint={t(staff ? "sec.hintStaff" : "sec.hint", { min })} />
        <Button title={t("sec.change")} onPress={changePassword} loading={busy === "pw"} disabled={!!busy || !pw.current_password || pw.new_password.length < min} />
        <Body muted style={{ marginTop: space(4) }}>{t("sec.lost")}</Body>
        <Button title={t("sec.signOutOthers")} variant="secondary" loading={busy === "out"} disabled={!!busy} style={{ marginTop: space(2) }}
          onPress={() => confirmAction(t("sec.confirmTitle"), t("sec.confirmBody"), t("sec.confirm"), signOutOthers, true, t("common.cancel"))} />
      </Card>
    </>
  );
}
