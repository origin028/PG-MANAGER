import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Pressable, Text } from "react-native";
import { ArrowLeft } from "phosphor-react-native";
import { Brand } from "@/components/brand";
import { Reveal } from "@/components/motion";
import { Button, ErrorBox, Field, Screen, Title } from "@/components/ui";
import { api } from "@/lib/api";
import { DEMO } from "@/demo"; // DEMO-MODE
import { DemoHint } from "@/demo/demo-entry"; // DEMO-MODE
import { useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";

const PHOTO = require("../../../assets/images/pg_property_06.jpg"); // reception lobby

export default function OwnerLogin() {
  const { signInWithTokens } = useSession();
  const params = useLocalSearchParams<{ email?: string }>();
  const [email, setEmail] = useState(params.email ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    setBusy(true); setError(null);
    try {
      const d = await api<{ access_token: string; refresh_token: string }>("/auth/login", {
        method: "POST", auth: false,
        json: { identifier: email.trim(), password, client_type: "admin_mobile" },
      });
      await signInWithTokens(d.access_token, d.refresh_token, "admin_mobile");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Screen narrow photo={PHOTO}>
      {router.canGoBack() ? (
        <Pressable onPress={() => router.back()} hitSlop={12} style={{ marginTop: space(3), alignSelf: "flex-start" }} accessibilityLabel="Back">
          <ArrowLeft size={24} color={color.ink} />
        </Pressable>
      ) : null}
      <Reveal index={0} style={{ marginTop: space(6) }}>
        <Brand suffix="Admin" size={30} />
      </Reveal>
      <Reveal index={1}><Title sub="Owners and kitchen staff sign in here.">Staff login</Title></Reveal>
      {DEMO && <DemoHint login="admin" password="admin" onUse={() => { setEmail("admin"); setPassword("admin"); }} />}{/* DEMO-MODE */}
      <Field label="Email or mobile" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" autoComplete="email" textContentType="username" />
      <Field label="Password" value={password} onChangeText={setPassword} secureTextEntry autoComplete="password" textContentType="password" onSubmitEditing={submit} />
      {error ? <ErrorBox message={error} /> : null}
      <Button title="Sign in" onPress={submit} loading={busy} disabled={!email || password.length < 4} style={{ marginTop: space(2) }} />
      <Pressable onPress={() => router.push({ pathname: "/create-password", params: email.trim() ? { email: email.trim() } : {} })} style={{ marginTop: space(5), alignSelf: "center" }}>
        <Text style={[type.label, { color: color.ink }]}>Forgot password?</Text>
      </Pressable>
      <Text style={[type.small, { color: color.ink3, textAlign: "center", marginTop: space(6) }]}>Developed by Origin</Text>
    </Screen>
  );
}
