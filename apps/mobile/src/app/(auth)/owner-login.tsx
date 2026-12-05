import { Image } from "expo-image";
import { router } from "expo-router";
import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { ArrowLeft } from "phosphor-react-native";
import { Button, ErrorBox, Field, Screen, Title } from "@/components/ui";
import { api } from "@/lib/api";
import { DEMO } from "@/demo"; // DEMO-MODE
import { DemoHint } from "@/demo/demo-entry"; // DEMO-MODE
import { useSession } from "@/lib/session";
import { color, space, type } from "@/lib/theme";

const ADMIN_LOGO = require("../../../assets/images/smart_group_admin_logo.jpg");

export default function OwnerLogin() {
  const { signInWithTokens } = useSession();
  const [email, setEmail] = useState("");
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
    <Screen narrow>
      <Pressable onPress={() => router.back()} hitSlop={12} style={{ marginTop: space(3) }} accessibilityLabel="Back">
        <ArrowLeft size={24} color={color.ink} />
      </Pressable>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2.5), marginTop: space(5) }}>
        <Image
          source={ADMIN_LOGO}
          style={{ width: 46, height: 46, borderRadius: 11, borderWidth: 1, borderColor: color.line }}
          contentFit="contain"
          accessibilityLabel="Smart Group Admin logo"
        />
        <Text style={[type.label, { fontSize: 16, color: color.ink }]}>Smart Group Admin</Text>
      </View>
      <Title sub="Owners and kitchen staff sign in here.">Staff login</Title>
      {DEMO && <DemoHint login="admin" password="admin" onUse={() => { setEmail("admin"); setPassword("admin"); }} />}{/* DEMO-MODE */}
      <Field label="Email or mobile" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" autoComplete="email" textContentType="username" />
      <Field label="Password" value={password} onChangeText={setPassword} secureTextEntry autoComplete="password" textContentType="password" onSubmitEditing={submit} />
      {error ? <ErrorBox message={error} /> : null}
      <Button title="Sign in" onPress={submit} loading={busy} disabled={!email || password.length < 4} style={{ marginTop: space(2) }} />
      <Pressable onPress={() => router.push(email.includes("@") ? { pathname: "/set-password", params: { email: email.trim() } } : "/set-password")} style={{ marginTop: space(5), alignSelf: "center" }}>
        <Text style={[type.label, { color: color.ink }]}>Forgot password?</Text>
      </Pressable>
    </Screen>
  );
}
