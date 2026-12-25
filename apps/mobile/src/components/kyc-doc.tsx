import { Image } from "expo-image";
import { useEffect, useRef, useState } from "react";
import { Modal, Pressable, View } from "react-native";
import { X } from "phosphor-react-native";
import { Body, Skeleton } from "@/components/ui";
import { loadProtectedImage } from "@/lib/owner";
import { color, radius, space } from "@/lib/theme";

/** One KYC document, fetched with the owner's token and decrypted server-side. Hidden if not
 * uploaded. Tap the thumbnail for a full-size view -- a 220x150 crop is too small to actually
 * read an ID card's text, which defeats the point of a verification screen. */
export function KycDoc({ residentId, doc, label, onMissing, onLoaded }: { residentId: string; doc: string; label: string; onMissing: () => void; onLoaded?: () => void }) {
  const [uri, setUri] = useState<string | null | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const onMissingRef = useRef(onMissing);
  const onLoadedRef = useRef(onLoaded);
  useEffect(() => {
    onMissingRef.current = onMissing;
    onLoadedRef.current = onLoaded;
  });
  useEffect(() => {
    let live = true;
    loadProtectedImage(`/residents/${residentId}/kyc-document/${doc}`)
      .then((u) => {
        if (!live) return;
        setUri(u);
        onLoadedRef.current?.();
      })
      .catch(() => {
        if (!live) return;
        setUri(null);
        onMissingRef.current();
      });
    return () => { live = false; };
  }, [residentId, doc]);
  if (uri === null) return null; // not provided for this verification method
  return (
    <View style={{ width: 220, gap: space(2) }}>
      {uri ? (
        <>
          <Pressable onPress={() => setOpen(true)} accessibilityRole="button" accessibilityLabel={`View ${label} full size`}>
            <Image source={uri} style={{ width: 220, height: 150, borderRadius: radius.md, backgroundColor: color.cream }} contentFit="cover" />
          </Pressable>
          <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
            <Pressable onPress={() => setOpen(false)} style={{ flex: 1, backgroundColor: "#000000ee", alignItems: "center", justifyContent: "center", padding: space(5) }}>
              <Image source={uri} style={{ width: "100%", height: "100%" }} contentFit="contain" />
              <Pressable onPress={() => setOpen(false)} hitSlop={12} accessibilityLabel="Close" style={{ position: "absolute", top: space(6), right: space(5), width: 40, height: 40, borderRadius: 20, backgroundColor: "#ffffff22", alignItems: "center", justifyContent: "center" }}>
                <X size={22} color="#fff" weight="bold" />
              </Pressable>
            </Pressable>
          </Modal>
        </>
      ) : <Skeleton w={220} h={150} r={radius.md} />}
      <Body muted>{label}</Body>
    </View>
  );
}

