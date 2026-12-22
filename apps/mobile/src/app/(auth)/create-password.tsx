import { router, useLocalSearchParams } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";
import { ArrowLeft, CheckCircle, EnvelopeSimple } from "phosphor-react-native";
import { Body, Button, ErrorBox, Field, Screen, Title } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { goBack } from "@/lib/nav";
import { passwordLink } from "@/lib/password-link";
import { useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";
import { IS_ADMIN_APP } from "@/lib/variant";

const PHOTO = require("../../../assets/images/pg_property_06.jpg"); // reception lobby

type Tokens = { access_token: string; refresh_token: string };
type Step = "checking" | "offline" | "form" | "done" | "ask" | "expired" | "sent";

/**
 * Everyone chooses their first password here, from the link in their email: owners, managers and staff
 * (also where they ask for a new link, "Forgot password?"), and residents from their welcome email.
 * Residents who forget their password later use /set-password and a 6-digit code.
 */
export default function CreatePassword() {
  const { me, signInWithTokens, signOut } = useSession();
  const params = useLocalSearchParams<{ email?: string }>();
  const [step, setStep] = useState<Step>(passwordLink.token() ? "checking" : "ask");
  const [email, setEmail] = useState(params.email ?? "");
  const [resident, setResident] = useState(false);
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [tokens, setTokens] = useState<Tokens | null>(null);
  const [wait, setWait] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  /** True when the error means the link is finished: then the page offers a new one. */
  const linkIsOver = useCallback((e: unknown) => {
    if (!(e instanceof ApiError) || e.code !== "LINK_INVALID") return false;
    passwordLink.clear();
    setError(null);
    setStep("expired");
    return true;
  }, []);

  // The router has already read the address by now and would write the token back, so tell it too.
  useEffect(() => { router.setParams({ "#": undefined }); }, []);

  useEffect(() => {
    if (step !== "checking") return;
    api<{ email: string; role?: string }>("/auth/password-link/check", { method: "POST", json: { token: passwordLink.token() }, auth: false }).then(
      (d) => { setEmail(d.email); setResident(d.role === "RESIDENT"); setError(null); setStep("form"); },
      (e) => { if (!linkIsOver(e)) { setError((e as Error).message); setStep("offline"); } },
    );
  }, [step, linkIsOver]);

  const rules = [
    resident ? { ok: pw.length >= 8, label: "At least 8 characters" } : { ok: pw.length >= 10, label: "At least 10 characters" },
    { ok: pw.length > 0 && pw === pw2, label: "Both passwords match" },
  ];
  const ready = rules.every((r) => r.ok);

  async function save() {
    if (!ready || busy) return;
    setBusy(true); setError(null);
    try {
      setTokens(await api<Tokens>("/auth/password-link/set", { method: "POST", json: { token: passwordLink.token(), new_password: pw }, auth: false }));
      passwordLink.clear();
      setStep("done");
    } catch (e) { if (!linkIsOver(e)) setError((e as Error).message); } finally { setBusy(false); }
  }

  async function enter() {
    if (!tokens) return;
    setBusy(true);
    if (me) await signOut(); // somebody else was signed in on this tab
    await signInWithTokens(tokens.access_token, tokens.refresh_token, resident ? "resident_mobile" : "admin_mobile");
    router.replace("/");
  }

  async function sendLink() {
    if (!email.trim() || busy) return;
    setBusy(true); setError(null);
    try {
      await api("/auth/password-link/request", { method: "POST", json: { identifier: email.trim() }, auth: false });
      setStep("sent"); setWait(60);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  if (step === "checking") {
    return (
      <Screen narrow photo={PHOTO}>
        <View style={{ marginTop: space(16), alignItems: "center", gap: space(4) }}>
          <ActivityIndicator color={color.ink} />
          <Body muted>Checking your link…</Body>
        </View>
      </Screen>
    );
  }

  return (
    <Screen narrow photo={PHOTO}>
      {step === "ask" || step === "sent" || step === "expired" ? (
        <Pressable onPress={goBack} hitSlop={12} style={{ marginTop: space(3), alignSelf: "flex-start" }} accessibilityRole="button" accessibilityLabel="Back">
          <ArrowLeft size={24} color={color.ink} />
        </Pressable>
      ) : null}

      {step === "offline" ? (
        <>
          <Title sub="Your link is still fine. We just couldn't check it.">Couldn&apos;t reach the server</Title>
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Try again" onPress={() => setStep("checking")} style={{ marginTop: space(2) }} />
        </>
      ) : step === "form" ? (
        <>
          <Title sub={`For ${email}. Only you will know this password.`}>Create your password</Title>
          <Field label="New password" value={pw} onChangeText={setPw} secureTextEntry autoComplete="new-password" textContentType="newPassword" autoFocus maxLength={128} />
          <Field label="Type it again" value={pw2} onChangeText={setPw2} secureTextEntry autoComplete="new-password" textContentType="newPassword" maxLength={128} onSubmitEditing={save} />
          <View style={{ gap: space(1.5), marginBottom: space(4) }}>
            {rules.map((r) => (
              <View key={r.label} style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                <CheckCircle size={18} weight={r.ok ? "fill" : "regular"} color={r.ok ? color.ok : color.ink3} />
                <Body muted={!r.ok} style={{ fontSize: 14 }}>{r.label}</Body>
              </View>
            ))}
            <Body muted style={{ fontSize: 14 }}>{resident ? "Don't use your mobile number or email." : "Don't use your name, email, phone number or the PG's name. Three unrelated words work well."}</Body>
          </View>
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Create password" onPress={save} loading={busy} disabled={!ready} style={{ marginTop: space(2) }} />
        </>
      ) : step === "done" ? (
        <View style={{ alignItems: "center", gap: space(3), marginTop: space(12) }}>
          <CheckCircle size={64} weight="fill" color={color.ok} />
          <Text style={[type.h1, { color: color.ink, textAlign: "center" }]} accessibilityRole="header">Password created</Text>
          <Body muted style={{ textAlign: "center" }}>Next time, sign in with {resident ? "your mobile number" : email} and your new password.</Body>
          <Button title="Open my PG" onPress={enter} loading={busy} style={{ alignSelf: "stretch", marginTop: space(4) }} />
        </View>
      ) : step === "sent" ? (
        <>
          <View style={{ marginTop: space(8) }}><EnvelopeSimple size={48} color={color.ink} weight="light" /></View>
          <Title sub={`If ${email.trim()} is the login of an owner, manager or staff member, we've emailed a link to create a new password. It works once, for 48 hours.`}>Check your email</Title>
          {error ? <ErrorBox message={error} /> : null}
          <Button title={wait > 0 ? `Send it again in ${wait}s` : "Send it again"} variant="secondary" onPress={sendLink} loading={busy} disabled={wait > 0} />
          <Body muted style={{ marginTop: space(6), fontSize: 13 }}>Nothing after a few minutes? Look in spam. Only the newest email works.</Body>
        </>
      ) : (
        <>
          {step === "expired"
            ? <Title sub="It may be older than 48 hours, already used, or replaced by a newer email. Enter your login and we'll send a new one.">This link no longer works</Title>
            : <Title sub="Enter your staff login. We'll email you a link to create a new password.">Forgot your password?</Title>}
          <Field label="Email or mobile" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" autoComplete="email" textContentType="username" maxLength={255} onSubmitEditing={sendLink} />
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Email me a link" onPress={sendLink} loading={busy} disabled={email.trim().length < 3} style={{ marginTop: space(2) }} />
          {IS_ADMIN_APP ? (
            <Body muted style={{ marginTop: space(6), fontSize: 13 }}>Kitchen login? Ask the owner to set a new password in the app.</Body>
          ) : (
            <Pressable onPress={() => router.replace("/set-password")} style={{ marginTop: space(5), alignSelf: "center" }}>
              <Text style={[type.label, { color: color.ink }]}>I&apos;m a resident</Text>
            </Pressable>
          )}
        </>
      )}
    </Screen>
  );
}
