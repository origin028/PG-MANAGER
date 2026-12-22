import { Text, View } from "react-native";
import { Fingerprint } from "phosphor-react-native";
import { PropertyPicker, Header, NoPropertyState } from "@/components/kit";
import { Badge, Body, Card, Empty, ErrorBox, LoadingCards, Screen, StatStrip } from "@/components/ui";
import { useFeatures } from "@/lib/features";
import { useProperties } from "@/lib/owner";
import { color, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Attendance = { currently_in: number; currently_out: number; punches: { resident_name?: string; device_user_id: string; direction: string; punched_at: string }[] };

export default function AttendanceScreen() {
  const { props, current, setCurrent, loading: propsLoading } = useProperties();
  const features = useFeatures();
  const off = features.known && !features.attendance;
  const att = useData<Attendance>(current && !off ? `/attendance?property_id=${current}` : null);
  if (off) {
    return (
      <Screen>
        <Header title="Attendance" />
        <Empty icon={<Fingerprint size={36} color={color.ink} weight="light" />} title="Attendance isn't available" body="No fingerprint machine is connected to this system, so there is nothing to show." />
      </Screen>
    );
  }
  return (
    <Screen onRefresh={att.reload} refreshing={att.refreshing}>
      <Header title="Attendance" sub="From the fingerprint machine, today." />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {propsLoading || att.loading ? <LoadingCards n={2} /> : !current ? <NoPropertyState /> : att.error && !att.isEmptyError ? <ErrorBox message={att.error} onRetry={att.reload} /> : att.data && att.data.punches.length ? (
        <>
          <StatStrip items={[{ label: "Inside now", value: att.data.currently_in }, { label: "Out", value: att.data.currently_out }]} />
          <Card style={{ marginTop: space(3), paddingVertical: space(1) }}>
            {[...att.data.punches].reverse().map((p, i) => (
              <View key={i} style={{ flexDirection: "row", alignItems: "center", paddingVertical: space(3), gap: space(3), borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
                <Text style={[type.body, { color: color.ink, flex: 1 }]}>{p.resident_name ?? `Fingerprint #${p.device_user_id}`}</Text>
                <Body muted>{new Date(p.punched_at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}</Body>
                <Badge label={p.direction === "IN" ? "In" : "Out"} tone={p.direction === "IN" ? "ok" : "neutral"} />
              </View>
            ))}
          </Card>
        </>
      ) : <Empty icon={<Fingerprint size={36} color={color.ink} weight="light" />} title="No entries yet today" body="Once the fingerprint machine is connected, entries and exits appear here." />}
    </Screen>
  );
}
