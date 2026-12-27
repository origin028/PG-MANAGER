import { Image } from "expo-image";
import { useRef, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { Camera, X } from "phosphor-react-native";
import { goBack } from "@/components/kit";
import { Button, ErrorBox, Field, Screen, tap, Choice } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { SNAPSHOT, appendFile, pickImage, type Picked } from "@/lib/upload";
import { color, radius, space, type } from "@/lib/theme";

const CATS = ["CLEANING", "ELECTRICAL", "PLUMBING", "WIFI", "FOOD", "CARPENTRY", "SAFETY", "OTHER"];

export default function NewComplaint() {
  const { t, tOr } = useI18n();
  const [category, setCategory] = useState("OTHER");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [photo, setPhoto] = useState<Picked | null>(null);
  const sent = useRef<{ uri: string; path: string } | null>(null); // already uploaded: a retry must not use up another upload
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    setBusy(true); setError(null);
    try {
      let photo_path: string | undefined;
      if (photo && sent.current?.uri === photo.uri) photo_path = sent.current.path;
      else if (photo) {
        const form = new FormData();
        await appendFile(form, "photo", photo);
        photo_path = (await api<{ photo_path: string }>("/resident/complaints/upload-photo", { method: "POST", body: form })).photo_path;
        sent.current = { uri: photo.uri, path: photo_path };
      }
      await api("/resident/complaints", { method: "POST", json: { category, title: title.trim(), description: description.trim() || title.trim(), photo_path } });
      goBack("/resident/help");
    } catch (e) {
      if (e instanceof ApiError && e.status === 400) sent.current = null; // expired: upload it again next time
      setError((e as Error).message);
    } finally { setBusy(false); }
  }

  return (
    <Screen>
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginTop: space(4), marginBottom: space(5) }}>
        <Text style={[type.h1, { color: color.ink }]}>{t("help.report")}</Text>
        <Pressable onPress={() => goBack("/resident/help")} hitSlop={12} accessibilityLabel={t("common.close")}><X size={26} color={color.ink} /></Pressable>
      </View>
      <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>{t("nc.kind")}</Text>
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
        {CATS.map((c) => {
          const on = c === category;
          const label = tOr(`category.${c}`, c.charAt(0) + c.slice(1).toLowerCase());
          return (
            <Choice key={c} label={label} on={on} onPress={() => setCategory(c)} />
          );
        })}
      </View>
      <View style={{ height: space(4) }} />
      <Field label={t("nc.shortTitle")} value={title} onChangeText={setTitle} placeholder={t("nc.titlePh")} maxLength={120} />
      <Field label={t("nc.details")} value={description} onChangeText={setDescription} multiline placeholder={t("nc.detailsPh")} />
      <Pressable onPress={async () => { tap(); try { const p = await pickImage("camera", false, SNAPSHOT); if (p) setPhoto(p); } catch (e) { setError((e as Error).message); } }}
        style={{ height: 150, borderRadius: radius.md, borderWidth: 1, borderStyle: photo ? "solid" : "dashed", borderColor: color.line, backgroundColor: color.card, overflow: "hidden", alignItems: "center", justifyContent: "center", marginBottom: space(4) }}>
        {photo ? <Image source={photo.uri} style={{ width: "100%", height: "100%" }} contentFit="cover" /> : (
          <View style={{ alignItems: "center", gap: space(2) }}>
            <Camera size={28} color={color.ink} weight="light" />
            <Text style={[type.label, { color: color.ink }]}>{t("nc.addPhoto")}</Text>
          </View>
        )}
      </Pressable>
      {photo && !busy ? <Pressable onPress={() => setPhoto(null)} hitSlop={8} accessibilityRole="button" style={{ alignSelf: "center", marginTop: -space(1), marginBottom: space(4) }}><Text style={[type.label, { color: color.bad }]}>{t("nc.removePhoto")}</Text></Pressable> : null}
      {error ? <ErrorBox message={error} /> : null}
      <Button title={t("nc.send")} onPress={submit} loading={busy} disabled={title.trim().length < 3} style={{ marginTop: space(2) }} />
    </Screen>
  );
}
