import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Pressable, Text } from "react-native";
import { ArrowLeft } from "@/components/icons";
import { Brand } from "@/components/brand";
import { Reveal } from "@/components/motion";
import { Body, Button, ErrorBox, Field, Screen, Title } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { DEMO } from "@/demo"; // DEMO-MODE
import { DemoHint } from "@/demo/demo-entry"; // DEMO-MODE
import { useI18n } from "@/lib/i18n";
import { goBack } from "@/lib/nav";
import { useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";

const PHOTO = require("../../../assets/images/pg_property_02.jpg"); // twin-sharing room

/** Resident sign-in: email or mobile + password, or a 6-digit code sent to their email (never by SMS). */
export default function ResidentLogin() {
  const { signInWithTokens } = useSession();
  const { t } = useI18n();
  const { mode } = useLocalSearchParams<{ mode?: string }>();
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [step, setStep] = useState<"phone" | "otp" | "password">(mode === "code" ? "phone" : "password");
  const [password, setPassword] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const digits = phone.replace(/\D/g, "").slice(-10);
  const isEmail = phone.includes("@");
  const identifier = isEmail ? phone.trim().toLowerCase() : digits;
  const emailOk = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(phone.trim());

  async function requestCode() {
    setBusy(true); setError(null);
    try {
      const d = await api<{ email_masked?: string }>("/auth/resident/login/otp/request", { method: "POST", json: { email: identifier }, auth: false });
      setSentTo(d.email_masked ?? t("login.yourEmail"));
      setStep("otp");
    } catch (e) {
      // Servers without code sign-in (404) still accept the password: switch instead of dead-ending.
      if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
        setStep("password");
        setError(t("login.codeUnavailable"));
      } else setError((e as Error).message);
    } finally { setBusy(false); }
  }

  async function passwordLogin() {
    setBusy(true); setError(null);
    try {
      const d = await api<{ access_token: string; refresh_token: string }>("/auth/login", { method: "POST", json: { identifier, password, client_type: "resident_mobile" }, auth: false });
      await signInWithTokens(d.access_token, d.refresh_token, "resident_mobile");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function verify() {
    setBusy(true); setError(null);
    try {
      const d = await api<{ access_token: string; refresh_token: string }>("/auth/resident/login/otp/verify", { method: "POST", json: { email: identifier, otp }, auth: false });
      await signInWithTokens(d.access_token, d.refresh_token, "resident_mobile");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Screen narrow photo={PHOTO}>
      <Pressable onPress={() => (step === "otp" ? setStep("phone") : goBack())} hitSlop={12} style={{ marginTop: space(3), alignSelf: "flex-start" }} accessibilityLabel={t("common.back")}>
        <ArrowLeft size={24} color={color.ink} />
      </Pressable>
      <Reveal index={0} style={{ marginTop: space(6) }}>
        <Brand suffix="PGs" size={30} />
      </Reveal>
      {step === "phone" ? (
        <>
          <Title sub={t("login.subCode")}>{t("login.welcomeBack")}</Title>
          {DEMO && <DemoHint login="0000000000" password="0000000000" onUse={() => { setPhone("0000000000"); setPassword("0000000000"); setStep("password"); }} />}{/* DEMO-MODE */}
          <Field label={t("login.emailLabel")} value={phone} onChangeText={setPhone} keyboardType="email-address" autoCapitalize="none" autoComplete="email" textContentType="emailAddress" maxLength={120} autoFocus />
          {error ? <ErrorBox message={error} /> : null}
          <Button title={t("login.sendCode")} onPress={requestCode} loading={busy} disabled={!emailOk} style={{ marginTop: space(2) }} />
          <Pressable onPress={() => { setError(null); setStep("password"); }} style={{ marginTop: space(5), alignSelf: "center" }}>
            <Text style={[type.label, { color: color.ink }]}>{t("login.usePassword")}</Text>
          </Pressable>
        </>
      ) : step === "password" ? (
        <>
          <Title sub={t("login.subPassword")}>{t("login.welcomeBack")}</Title>
          {DEMO && <DemoHint login="0000000000" password="0000000000" onUse={() => { setPhone("0000000000"); setPassword("0000000000"); setStep("password"); }} />}{/* DEMO-MODE */}
          <Field label={t("login.mobileOrEmail")} value={phone} onChangeText={setPhone} autoCapitalize="none" keyboardType="email-address" autoComplete="username" textContentType="username" maxLength={120} />
          <Field label={t("login.password")} value={password} onChangeText={setPassword} secureTextEntry autoComplete="password" textContentType="password" onSubmitEditing={passwordLogin} />
          {error ? <ErrorBox message={error} /> : null}
          <Button title={t("common.signIn")} onPress={passwordLogin} loading={busy} disabled={(!isEmail && digits.length !== 10) || password.length < 4} style={{ marginTop: space(2) }} />
          <Pressable onPress={() => router.push(isEmail ? { pathname: "/set-password", params: { email: identifier } } : "/set-password")} style={{ marginTop: space(5), alignSelf: "center" }}>
            <Text style={[type.label, { color: color.ink }]}>{t("login.forgot")}</Text>
          </Pressable>
          <Pressable onPress={() => { setError(null); if (!isEmail) setPhone(""); setStep("phone"); }} style={{ marginTop: space(5), alignSelf: "center" }}>
            <Text style={[type.label, { color: color.ink }]}>{t("login.useCode")}</Text>
          </Pressable>
        </>
      ) : (
        <>
          <Title sub={t("login.enterCode", { to: sentTo })}>{t("common.checkEmail")}</Title>
          <Field label={t("common.code6")} value={otp} onChangeText={(t) => setOtp(t.replace(/\D/g, "").slice(0, 6))} keyboardType="number-pad" autoComplete="one-time-code" textContentType="oneTimeCode" autoFocus style={{ letterSpacing: 8, fontSize: 22 } as never} />
          {error ? <ErrorBox message={error} /> : null}
          <Button title={t("common.signIn")} onPress={verify} loading={busy} disabled={otp.length !== 6} style={{ marginTop: space(2) }} />
          <Pressable onPress={requestCode} style={{ marginTop: space(5), alignSelf: "center" }}>
            <Text style={[type.label, { color: color.ink }]}>{t("common.sendNewCode")}</Text>
          </Pressable>
          <Body muted style={{ marginTop: space(6), textAlign: "center", fontSize: 13 }}>{t("login.noCode")}</Body>
        </>
      )}
      <Body muted style={{ marginTop: space(8), textAlign: "center" }}>
        {t("login.footer")}
      </Body>
    </Screen>
  );
}
