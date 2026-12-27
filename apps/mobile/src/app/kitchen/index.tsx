import { CameraView, useCameraPermissions } from "expo-camera";
import * as Haptics from "expo-haptics";
import { useRef, useState } from "react";
import { Platform, Pressable, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { CheckCircle, Prohibit, Scan as ScanIcon, WifiSlash } from "@/components/icons";
import { Body, Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { color, radius, space, type } from "@/lib/theme";

type Result = { ok: boolean; status: string; message: string; meal?: string | null; resident?: { name?: string; room?: string; bed?: string } | null };
/** The scanner could not get an answer (no internet, server busy): not a refusal, so it is shown in amber. */
type Unchecked = { unchecked: true; message: string };

/** A pass held under the camera is read many times a second: the same pass within this window shows the
 * answer it already got, instead of asking again (which would say "already had breakfast"). */
const SAME_PASS_MS = 60_000;
const SHOW_MS = { ok: 3500, refused: 5000, unchecked: 4000 };

/** Kitchen scanner: point at a resident's meal pass; green means serve, red shows why not. */
export default function KitchenScan() {
  const [permission, requestPermission] = useCameraPermissions();
  const [result, setResult] = useState<Result | Unchecked | null>(null);
  const busy = useRef(false);
  const last = useRef<{ token: string; at: number; result: Result } | null>(null);
  const hide = useRef<ReturnType<typeof setTimeout> | null>(null);

  function show(r: Result | Unchecked) {
    setResult(r);
    if (hide.current) clearTimeout(hide.current);
    hide.current = setTimeout(() => setResult(null), "unchecked" in r ? SHOW_MS.unchecked : r.ok ? SHOW_MS.ok : SHOW_MS.refused);
  }

  async function onScan(data: string) {
    if (busy.current || result) return;
    const prev = last.current;
    if (prev && prev.token === data && Date.now() - prev.at < SAME_PASS_MS) {
      // The same pass again: the same answer, marked as a repeat so nobody serves a second plate.
      const ago = Math.max(1, Math.round((Date.now() - prev.at) / 1000));
      show({ ...prev.result, message: `${prev.result.message} Same pass scanned ${ago}s ago: counted once.` });
      return;
    }
    busy.current = true;
    try {
      const r = await api<Result>("/kitchen/scan", { method: "POST", json: { token: data } });
      last.current = { token: data, at: Date.now(), result: r };
      show(r);
      if (Platform.OS !== "web") Haptics.notificationAsync(r.ok ? Haptics.NotificationFeedbackType.Success : Haptics.NotificationFeedbackType.Error).catch(() => {});
    } catch (e) {
      const offline = e instanceof ApiError && e.status === 0;
      show({ unchecked: true, message: offline ? "No internet. Check the connection and scan again." : `Couldn't check this pass. Scan again. (${(e as Error).message})` });
      if (Platform.OS !== "web") Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning).catch(() => {});
    } finally {
      busy.current = false;
    }
  }

  if (!permission) return <View style={{ flex: 1, backgroundColor: color.ink }} />;
  if (!permission.granted) {
    return (
      <SafeAreaView style={{ flex: 1, backgroundColor: color.bg, alignItems: "center", justifyContent: "center", padding: space(6) }}>
        <View style={{ width: "100%", maxWidth: 460, backgroundColor: color.card, borderRadius: radius.lg + 4, borderWidth: 1, borderColor: color.line, padding: space(7), alignItems: "center", gap: space(4) }}>
          <View style={{ width: 84, height: 84, borderRadius: 24, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
            <ScanIcon size={44} color={color.accent} weight="regular" />
          </View>
          <Text style={[type.h1, { color: color.ink, textAlign: "center" }]}>Scan meal passes</Text>
          <Body muted style={{ textAlign: "center" }}>Turn on the camera once. Then hold each resident's meal pass in front of it.</Body>
          <View style={{ alignSelf: "stretch", gap: space(3), marginVertical: space(2) }}>
            {["Green screen: serve the meal.", "Red screen: don't serve. It shows why.", "Each pass works once per meal."].map((line, i) => (
              <View key={line} style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
                <View style={{ width: 28, height: 28, borderRadius: 14, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
                  <Text style={[type.small, { color: color.ink, fontWeight: "700" }]}>{i + 1}</Text>
                </View>
                <Text style={[type.body, { color: color.ink2, flex: 1 }]}>{line}</Text>
              </View>
            ))}
          </View>
          <Button title="Turn on camera" onPress={requestPermission} style={{ alignSelf: "stretch" }} />
        </View>
      </SafeAreaView>
    );
  }

  return (
    <View style={{ flex: 1, backgroundColor: "#000" }}>
      <CameraView style={StyleSheet.absoluteFill} facing="back" barcodeScannerSettings={{ barcodeTypes: ["qr"] }} onBarcodeScanned={({ data }) => onScan(data)} />
      <SafeAreaView style={{ flex: 1, justifyContent: "space-between", padding: space(5) }} pointerEvents="box-none">
        <View style={{ alignSelf: "center", backgroundColor: "rgba(0,0,0,0.55)", borderRadius: radius.pill, paddingHorizontal: space(4), paddingVertical: space(2) }}>
          <Text style={[type.label, { color: "#fff" }]}>Scan a resident's meal pass</Text>
        </View>
        <View style={{ alignSelf: "center", width: 250, height: 250, borderRadius: radius.lg, borderWidth: 3, borderColor: "rgba(255,255,255,0.9)" }} />
        <View style={{ height: 40 }} />
      </SafeAreaView>
      {result && "unchecked" in result ? (
        <Pressable onPress={() => setResult(null)} accessibilityRole="button" accessibilityLabel="Dismiss and scan again"
          style={[StyleSheet.absoluteFill, { backgroundColor: color.warn, alignItems: "center", justifyContent: "center", padding: space(8), gap: space(3) }]}>
          <WifiSlash size={96} color="#fff" weight="bold" />
          <Text accessibilityLiveRegion="assertive" style={{ fontSize: 34, fontWeight: "800", color: "#fff", textAlign: "center", letterSpacing: -0.8 }}>Not checked</Text>
          <Body style={{ color: "#ffffffee", textAlign: "center", marginTop: space(2) }}>{result.message}</Body>
          <Body style={{ color: "#ffffffcc", textAlign: "center" }}>Tap to scan again</Body>
        </Pressable>
      ) : result ? (
        <Pressable onPress={() => setResult(null)} accessibilityRole="button" accessibilityLabel="Dismiss and scan the next pass"
          style={[StyleSheet.absoluteFill, { backgroundColor: result.ok ? color.ok : color.bad, alignItems: "center", justifyContent: "center", padding: space(8), gap: space(3) }]}>
          {result.ok ? <CheckCircle size={96} color="#fff" weight="fill" /> : <Prohibit size={96} color="#fff" weight="bold" />}
          <Text accessibilityLiveRegion="assertive" style={{ fontSize: 34, fontWeight: "800", color: "#fff", textAlign: "center", letterSpacing: -0.8 }}>{result.ok ? "Serve" : "Don't serve"}</Text>
          {result.resident?.name ? <Text style={[type.h2, { color: "#fff", textAlign: "center" }]}>{result.resident.name}</Text> : null}
          {result.resident?.room ? <Body style={{ color: "#ffffffdd" }}>Room {result.resident.room}{result.resident.bed ? `, bed ${result.resident.bed}` : ""}</Body> : null}
          <Body style={{ color: "#ffffffee", textAlign: "center", marginTop: space(2) }}>{result.message}</Body>
        </Pressable>
      ) : null}
    </View>
  );
}
