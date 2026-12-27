import { router, useLocalSearchParams } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { ArrowLeft, CheckCircle } from "phosphor-react-native";
import { Body, Button, ErrorBox, Field, Screen, Title } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { goBack } from "@/lib/nav";
import { color, space, type } from "@/lib/theme";
import { IS_ADMIN_APP } from "@/lib/variant";

const PHOTO = require("../../../assets/images/pg_property_10.jpg"); // elevator lobby

/**
 * One screen for both: a new resident setting their first password (code from the welcome email)
 * and anyone who forgot their password. Email -> 6-digit code -> new password.
 */
export default function SetPassword() {
  const params = useLocalSearchParams<{ email?: string; code?: string }>();
  const { t } = useI18n();
  const [email, setEmail] = useState(params.email ?? "");
  // The welcome-email link already carries a real code, so it opens straight on this step --
  // no extra "email me a code" tap and no second email.
  const [step, setStep] = useState<"email" | "code" | "done">(params.email && params.code ? "code" : "email");
  const [code, setCode] = useState(params.code ?? "");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [wait, setWait] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  const cleanEmail = email.trim().toLowerCase();
  const emailOk = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail);
  const rules = [
    { ok: pw.length >= 8, label: t("common.min8") },
    { ok: /[A-Za-z]/.test(pw) && /\d/.test(pw), label: t("setpw.letterNumber") },
    { ok: pw.length > 0 && pw === pw2, label: t("common.bothMatch") },
  ];

  async function sendCode() {
    setBusy(true); setError(null);
    try {
      await api("/auth/change-password/request-otp", { method: "POST", json: { email: cleanEmail }, auth: false });
      setStep("code"); setWait(60);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function save() {
    setBusy(true); setError(null);
    try {
      await api("/auth/change-password/reset-with-otp", { method: "POST", json: { email: cleanEmail, otp: code, new_password: pw }, auth: false });
      setStep("done");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Screen narrow photo={PHOTO}>
      <Pressable onPress={() => (step === "code" ? setStep("email") : goBack())} hitSlop={12} style={{ marginTop: space(3) }} accessibilityLabel={t("common.back")}>
        <ArrowLeft size={24} color={color.ink} />
      </Pressable>

      {step === "email" ? (
        <>
          <Title sub={t("setpw.sub")}>{t("setpw.title")}</Title>
          <Field label={t("common.email")} value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" autoComplete="email" textContentType="username" autoFocus />
          {error ? <ErrorBox message={error} /> : null}
          <Button title={t("setpw.emailMe")} onPress={sendCode} loading={busy} disabled={!emailOk} style={{ marginTop: space(2) }} />
          <Pressable onPress={() => { setError(null); setStep("code"); }} disabled={!emailOk} style={{ marginTop: space(5), alignSelf: "center", opacity: emailOk ? 1 : 0.4 }}>
            <Text style={[type.label, { color: color.ink }]}>{t("setpw.haveCode")}</Text>
          </Pressable>
        </>
      ) : step === "code" ? (
        <>
          <Title sub={t("setpw.codeSub", { email: cleanEmail })}>{t("common.checkEmail")}</Title>
          <Field
            label={t("common.code6")}
            value={code}
            onChangeText={(t) => setCode(t.replace(/\D/g, "").slice(0, 6))}
            keyboardType="number-pad"
            autoComplete="one-time-code"
            textContentType="oneTimeCode"
            placeholder="000000"
            autoFocus={!code}
            hint={code ? t("setpw.prefilled") : t("setpw.checkForCode")}
            style={{ letterSpacing: 8, fontSize: 22, fontWeight: "700", textAlign: "center" } as never}
          />
          <Field label={t("common.newPassword")} value={pw} onChangeText={setPw} secureTextEntry autoComplete="new-password" textContentType="newPassword" autoFocus={!!code && code.length === 6} />
          <Field label={t("common.typeAgain")} value={pw2} onChangeText={setPw2} secureTextEntry autoComplete="new-password" textContentType="newPassword" onSubmitEditing={save} />
          <View style={{ gap: space(1.5), marginBottom: space(4) }}>
            {rules.map((r) => (
              <View key={r.label} style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                <CheckCircle size={18} weight={r.ok ? "fill" : "regular"} color={r.ok ? color.ok : color.ink3} />
                <Body muted={!r.ok} style={{ fontSize: 14 }}>{r.label}</Body>
              </View>
            ))}
          </View>
          {error ? <ErrorBox message={error} /> : null}
          <Button title={t("setpw.save")} onPress={save} loading={busy} disabled={code.length !== 6 || !rules.every((r) => r.ok)} style={{ marginTop: space(2) }} />
          <Pressable onPress={sendCode} disabled={wait > 0 || busy} style={{ marginTop: space(5), alignSelf: "center", opacity: wait > 0 ? 0.4 : 1 }}>
            <Text style={[type.label, { color: color.ink }]}>{wait > 0 ? t("common.sendNewCodeIn", { s: wait }) : t("common.sendNewCode")}</Text>
          </Pressable>
          <Body muted style={{ marginTop: space(6), textAlign: "center", fontSize: 13 }}>{t("setpw.noEmail")}</Body>
        </>
      ) : (
        <View style={{ alignItems: "center", gap: space(3), marginTop: space(12) }}>
          <CheckCircle size={64} weight="fill" color={color.ok} />
          <Text style={[type.h1, { color: color.ink, textAlign: "center" }]}>{t("setpw.done")}</Text>
          <Body muted style={{ textAlign: "center" }}>{t("setpw.doneSub")}</Body>
          {IS_ADMIN_APP ? (
            <Button title={t("common.signIn")} onPress={() => router.replace("/owner-login")} style={{ alignSelf: "stretch", marginTop: space(4) }} />
          ) : (
            <Button title={t("common.signIn")} onPress={() => router.replace("/resident-login?mode=password")} style={{ alignSelf: "stretch", marginTop: space(4) }} />
          )}
        </View>
      )}
    </Screen>
  );
}
