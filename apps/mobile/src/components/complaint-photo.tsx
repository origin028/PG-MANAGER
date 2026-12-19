import { Image } from "expo-image";
import { useEffect, useState } from "react";
import { Pressable } from "react-native";
import { SmallButton } from "@/components/kit";
import { Body, Skeleton } from "@/components/ui";
import { loadProtectedImage } from "@/lib/owner";
import { color, radius } from "@/lib/theme";

/** The photo sent with a complaint. `auto` shows it straight away; otherwise it loads when asked for. Tap to see all of it. */
export function ComplaintPhoto({ complaintId, auto }: { complaintId: string; auto: boolean }) {
  const [wanted, setWanted] = useState(auto);
  const [uri, setUri] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [whole, setWhole] = useState(false);

  useEffect(() => {
    if (!wanted) return;
    let alive = true;
    loadProtectedImage(`/complaints/${complaintId}/photo`).then((u) => { if (alive) setUri(u); }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [complaintId, wanted]);

  if (failed) return <Body muted>The photo could not be loaded.</Body>;
  if (!wanted) return <SmallButton label="Show photo" tone="light" onPress={() => setWanted(true)} />;
  if (!uri) return <Skeleton w="100%" h={180} r={radius.md} />;
  return (
    <Pressable onPress={() => setWhole(!whole)} accessibilityRole="imagebutton" accessibilityLabel={whole ? "Photo of the issue, show smaller" : "Photo of the issue, show all of it"}>
      <Image source={uri} style={{ width: "100%", height: whole ? 420 : 180, borderRadius: radius.md, backgroundColor: color.cream }} contentFit={whole ? "contain" : "cover"} />
    </Pressable>
  );
}
