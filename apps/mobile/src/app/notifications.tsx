/** Derived notifications feed — there is no backend notifications table or read/unread
 * tracking. This screen just re-reads data the app already fetches elsewhere (dashboard,
 * complaints, announcements, KYC portal status) and lays it out as a single timeline. */
import { router } from "expo-router";
import { Text, View } from "react-native";
import { Bell, CheckCircle, IdentificationCard, Megaphone, Wallet } from "phosphor-react-native";
import { Header } from "@/components/kit";
import { IconTile, Reveal } from "@/components/motion";
import { Body, Card, Empty, ErrorBox, LoadingCards, Screen } from "@/components/ui";
import { fmtDate } from "@/lib/dates";
import { color, rupees, space, type, type Tint } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Dashboard = { rent_summary: { outstanding_dues: number; rent_due_date?: string } };
type Complaint = { id: string; title: string; status: string; updated_at: string };
type Announcement = { id: string; title: string; content: string; created_at: string };
type Portal = { kyc_status: string; kyc_submitted: boolean; days_left: number | null };

type Row = { id: string; icon: typeof Bell; tone: Tint; title: string; body: string; date?: string; onPress: () => void };

export default function Notifications() {
  const dash = useData<Dashboard>("/resident/dashboard");
  const complaints = useData<Complaint[]>("/resident/complaints");
  const news = useData<Announcement[]>("/announcements/resident");
  const portal = useData<Portal>("/resident/portal");
  const loading = dash.loading || complaints.loading || news.loading || portal.loading;

  const failed = [dash, complaints, news, portal].find((x) => x.error && !x.isEmptyError);
  const reload = () => { dash.reload(); complaints.reload(); news.reload(); portal.reload(); };

  const rows: Row[] = [];
  const due = dash.data?.rent_summary.outstanding_dues ?? 0;
  if (due > 0) {
    rows.push({ id: "rent", icon: Wallet, tone: "amber", title: "Rent reminder", body: `${rupees(due)} is due${dash.data?.rent_summary.rent_due_date ? ` on ${fmtDate(dash.data.rent_summary.rent_due_date)}` : ""}.`, onPress: () => router.push("/resident/pay") });
  }
  const k = portal.data;
  if (k && k.kyc_status !== "VERIFIED" && (!k.kyc_submitted || k.kyc_status === "REJECTED")) {
    rows.push({ id: "kyc", icon: IdentificationCard, tone: "blue", title: "KYC pending", body: k.days_left != null ? `${k.days_left} day${k.days_left === 1 ? "" : "s"} left to finish your KYC.` : "Finish your KYC to keep full app access.", onPress: () => router.push("/complete-kyc") });
  }
  (complaints.data ?? []).filter((c) => c.status === "RESOLVED").forEach((c) =>
    rows.push({ id: `c-${c.id}`, icon: CheckCircle, tone: "green", title: "Complaint resolved", body: c.title, date: c.updated_at, onPress: () => router.push("/resident/help") }));
  (news.data ?? []).forEach((a) =>
    rows.push({ id: `a-${a.id}`, icon: Megaphone, tone: "violet", title: a.title, body: a.content, date: a.created_at, onPress: () => router.push("/resident") }));

  rows.sort((a, b) => (b.date ?? "9999").localeCompare(a.date ?? "9999"));

  return (
    <Screen onRefresh={reload} refreshing={dash.refreshing}>
      <Header title="Notifications" />
      {!loading && failed ? <View style={{ marginBottom: space(3) }}><ErrorBox message={failed.error!} onRetry={reload} /></View> : null}
      {loading ? <LoadingCards n={3} /> : rows.length ? (
        <View style={{ gap: space(2) }}>
          {rows.map((r, i) => (
            <Reveal key={r.id} index={i}>
              <Card onPress={r.onPress} style={{ flexDirection: "row", gap: space(3) }}>
                <IconTile icon={r.icon} tone={r.tone} size={38} />
                <View style={{ flex: 1, gap: 2 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                    <Text style={[type.label, { color: color.ink, flex: 1 }]} numberOfLines={1}>{r.title}</Text>
                    {r.date ? <Text style={[type.small, { color: color.ink3 }]}>{fmtDate(r.date)}</Text> : null}
                  </View>
                  <Body>{r.body}</Body>
                </View>
              </Card>
            </Reveal>
          ))}
        </View>
      ) : failed ? null : <Empty icon={<Bell size={40} color={color.ink} weight="light" />} title="You're all caught up" body="Nothing needs your attention right now." />}
    </Screen>
  );
}
