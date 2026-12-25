/** ID photo picker shared by "Join a home" and "Finish your KYC". */
import { Image } from "expo-image";
import { useState } from "react";
import { Modal, Platform, Pressable, Text, View } from "react-native";
import { Camera, CheckCircle, Images, X } from "phosphor-react-native";
import { Segmented, tap } from "@/components/ui";
import { appendFile, pickImage, type Picked } from "@/lib/upload";
import { color, radius, shadow, space, type } from "@/lib/theme";

export type DocKey = "aadhaar_front_file" | "aadhaar_back_file" | "pan_card_file" | "passport_file" | "resident_selfie_file";
export type Docs = Partial<Record<DocKey, Picked>>;
export type Method = "Aadhaar + PAN" | "Passport Only";

export const DOC_LABEL: Record<DocKey, string> = {
  aadhaar_front_file: "Aadhaar front",
  aadhaar_back_file: "Aadhaar back",
  pan_card_file: "PAN card",
  passport_file: "Passport photo page",
  resident_selfie_file: "Your selfie",
};

export const neededDocs = (m: Method, includeSelfie = true): DocKey[] => {
  const base: DocKey[] = m === "Aadhaar + PAN" ? ["aadhaar_front_file", "aadhaar_back_file", "pan_card_file"] : ["passport_file"];
  return includeSelfie ? [...base, "resident_selfie_file"] : base;
};

export async function appendDocs(form: FormData, method: Method, docs: Docs, includeSelfie = true) {
  for (const k of neededDocs(method, includeSelfie)) {
    if (docs[k]) await appendFile(form, k, docs[k]!);
  }
}

/** Our own bottom-sheet source picker, replacing the plain native action sheet. */
function SourceSheet({ title, onPick, onClose }: { title: string; onPick: (src: "camera" | "library") => void; onClose: () => void }) {
  const option = (icon: typeof Camera, label: string, src: "camera" | "library") => (
    <Pressable onPress={() => { tap(); onPick(src); }} style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(4) }}>
      <View style={{ width: 44, height: 44, borderRadius: radius.md, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
        {icon === Camera ? <Camera size={22} color={color.ink} weight="light" /> : <Images size={22} color={color.ink} weight="light" />}
      </View>
      <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>{label}</Text>
    </Pressable>
  );
  return (
    <Modal transparent animationType="fade" onRequestClose={onClose}>
      <Pressable onPress={onClose} style={{ flex: 1, backgroundColor: "#00000055", justifyContent: "flex-end" }}>
        <Pressable onPress={(e) => e.stopPropagation()} style={[{ backgroundColor: color.bg, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: space(5), paddingBottom: space(8) }, shadow]}>
          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: space(2) }}>
            <Text style={[type.h2, { color: color.ink }]}>{title}</Text>
            <Pressable onPress={onClose} hitSlop={12} accessibilityLabel="Close"><X size={22} color={color.ink3} /></Pressable>
          </View>
          <View style={{ borderTopWidth: 1, borderColor: color.line }}>
            {option(Camera, "Take photo", "camera")}
            <View style={{ height: 1, backgroundColor: color.line }} />
            {option(Images, "Choose from photos", "library")}
          </View>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

export function KycDocPicker({ method, onMethod, docs, onDocs, onError, includeSelfie = true }: {
  method: Method; onMethod: (m: Method) => void; docs: Docs; onDocs: (d: Docs) => void; onError: (msg: string) => void; includeSelfie?: boolean;
}) {
  const [sheetFor, setSheetFor] = useState<DocKey | null>(null);

  async function pick(key: DocKey, src: "camera" | "library") {
    setSheetFor(null);
    try {
      const p = await pickImage(src, key === "resident_selfie_file");
      if (p) onDocs({ ...docs, [key]: p });
    } catch (e) { onError((e as Error).message); }
  }
  const choose = (key: DocKey) => (Platform.OS === "web" ? pick(key, "library") : setSheetFor(key));

  return (
    <>
      <Segmented value={method} onChange={(v) => { onMethod(v); onDocs(docs.resident_selfie_file && !includeSelfie ? { resident_selfie_file: docs.resident_selfie_file } : {}); }} options={[{ value: "Aadhaar + PAN", label: "Aadhaar + PAN" }, { value: "Passport Only", label: "Passport" }]} />
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(3), marginTop: space(5) }}>
        {neededDocs(method, includeSelfie).map((k) => (
          <Pressable key={k} onPress={() => { tap(); choose(k); }} accessibilityLabel={DOC_LABEL[k]}
            style={{ width: "47.5%", aspectRatio: 1.25, borderRadius: radius.md, overflow: "hidden", backgroundColor: color.card, borderWidth: 1, borderColor: docs[k] ? color.ink : color.line, borderStyle: docs[k] ? "solid" : "dashed" }}>
            {docs[k] ? (
              <>
                <Image source={docs[k]!.uri} style={{ flex: 1 }} contentFit="cover" />
                <View style={{ position: "absolute", top: 8, right: 8, backgroundColor: color.card, borderRadius: 99 }}><CheckCircle size={24} weight="fill" color={color.ok} /></View>
              </>
            ) : (
              <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: space(2) }}>
                <Camera size={26} color={color.ink} weight="light" />
                <Text style={[type.label, { color: color.ink }]}>{DOC_LABEL[k]}</Text>
              </View>
            )}
          </Pressable>
        ))}
      </View>
      {sheetFor ? <SourceSheet title={DOC_LABEL[sheetFor]} onPick={(src) => pick(sheetFor, src)} onClose={() => setSheetFor(null)} /> : null}
    </>
  );
}
