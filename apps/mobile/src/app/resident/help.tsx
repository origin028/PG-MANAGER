import { router, useFocusEffect } from "expo-router";
import { useCallback } from "react";
import { Text, View } from "react-native";
import { CheckCircle, Clock, Plus, Wrench } from "phosphor-react-native";
import { ComplaintPhoto } from "@/components/complaint-photo";
import { IconTile, Reveal } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Title, pretty, statusTone } from "@/components/ui";
import { fmtDate } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { color, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Complaint = { id: string; title: string; category: string; status: string; created_at: string; resolution_notes?: string; photo_path?: string | null };

export default function Help() {
  const { data, error, isEmptyError, loading, refreshing, reload } = useData<Complaint[]>("/resident/complaints");
  const { t, tOr } = useI18n();
  useFocusEffect(useCallback(() => { reload(); }, [reload]));

  return (
    <Screen onRefresh={reload} refreshing={refreshing}>
      <Title sub={t("help.sub")}>{t("help.title")}</Title>
      <Button title={t("help.report")} icon={<Plus size={18} color={color.onAccent} weight="bold" />} onPress={() => router.push("/new-complaint")} />
      <View style={{ height: space(5) }} />
      {loading ? <LoadingCards n={2} /> : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : data?.length ? (
        <View style={{ gap: space(3) }}>
          {data.map((c, i) => (
            <Reveal key={c.id} index={i}>
            <Card style={{ gap: space(2) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: space(3) }}>
                <IconTile icon={["RESOLVED", "CLOSED"].includes(c.status) ? CheckCircle : c.status === "IN_PROGRESS" ? Wrench : Clock} tone={["RESOLVED", "CLOSED"].includes(c.status) ? "green" : c.status === "IN_PROGRESS" ? "blue" : "amber"} size={38} />
                <Text style={[type.label, { color: color.ink, fontSize: 16, flex: 1 }]}>{c.title}</Text>
                <Badge label={tOr(`complaint.${c.status}`, pretty(c.status))} tone={statusTone(c.status)} />
              </View>
              <Body muted>{tOr(`category.${c.category}`, pretty(c.category))}, {fmtDate(c.created_at)}</Body>
              {c.photo_path ? <ComplaintPhoto complaintId={c.id} auto={!["RESOLVED", "CLOSED"].includes(c.status)} /> : null}
              {c.resolution_notes ? <Body>{c.resolution_notes}</Body> : null}
            </Card>
            </Reveal>
          ))}
        </View>
      ) : <Empty icon={<Wrench size={44} color={color.ink} weight="light" />} title={t("help.emptyTitle")} body={t("help.emptyBody")} />}
    </Screen>
  );
}
