import { router, useFocusEffect } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { Text, View } from "react-native";
import { Bell, CheckCircle, ForkKnife, IdentificationCard, Megaphone, Wallet } from "phosphor-react-native";
import { Header } from "@/components/kit";
import { IconTile, Reveal } from "@/components/motion";
import { Body, Card, Empty, ErrorBox, LoadingCards, Screen } from "@/components/ui";
import { fmtDateDMY } from "@/lib/dates";
import {
  DEFAULT_PREFS,
  detectFoodMenuChange,
  loadNotificationPrefs,
  type NotificationPrefs,
} from "@/lib/notification-prefs";
import { color, rupees, space, type, type Tint } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Dashboard = { rent_summary: { outstanding_dues: number; rent_due_date?: string } };
type Payment = { id?: string; amount: number; status: string; paid_at?: string; created_at?: string; billing_month?: string; payment_mode?: string };
type Complaint = { id: string; title: string; status: string; updated_at: string };
type Announcement = { id: string; title: string; content: string; created_at: string };
type Portal = { kyc_status: string; kyc_submitted: boolean; days_left: number | null };
type Meal = { meal_type: string; dishes: string[]; start_time?: string; end_time?: string; updated_at?: string };
type MenuRes = { menu_by_day: Record<string, Meal[]> };

type NotifRow = { id: string; icon: typeof Bell; tone: Tint; title: string; body: string; date?: string; onPress: () => void };

export default function Notifications() {
  const dash = useData<Dashboard>("/resident/dashboard");
  const pays = useData<Payment[]>("/resident/payments");
  const complaints = useData<Complaint[]>("/resident/complaints");
  const news = useData<Announcement[]>("/announcements/resident");
  const portal = useData<Portal>("/resident/portal");
  const menu = useData<MenuRes>("/resident/food-menu");

  const [prefs, setPrefs] = useState<NotificationPrefs>(DEFAULT_PREFS);
  const [menuNotif, setMenuNotif] = useState<{ id: string; title: string; body: string; date: string } | null>(null);

  const loadPrefs = useCallback(() => {
    loadNotificationPrefs().then(setPrefs);
  }, []);

  useFocusEffect(loadPrefs);

  useEffect(() => {
    if (!menu.data?.menu_by_day) return;
    let alive = true;
    detectFoodMenuChange(menu.data.menu_by_day).then((res) => {
      if (alive) setMenuNotif(res);
    });
    return () => { alive = false; };
  }, [menu.data]);

  const loading = dash.loading || complaints.loading || news.loading || portal.loading;
  const failed = [dash, complaints, news, portal].find((x) => x.error && !x.isEmptyError);
  const reload = () => {
    dash.reload();
    pays.reload();
    complaints.reload();
    news.reload();
    portal.reload();
    menu.reload();
    loadPrefs();
  };

  const rows: NotifRow[] = [];
  const seen = new Set<string>();
  const add = (r: NotifRow) => {
    if (seen.has(r.id)) return;
    seen.add(r.id);
    rows.push(r);
  };

  // 1. Rent notifications (respects rent_notifications toggle; Paid ONLY after verified SUCCESS/PAID)
  if (prefs.rent_notifications) {
    const due = dash.data?.rent_summary.outstanding_dues ?? 0;
    if (due > 0) {
      add({
        id: "rent-due",
        icon: Wallet,
        tone: "amber",
        title: "Rent due",
        body: `${rupees(due)} due${dash.data?.rent_summary.rent_due_date ? ` on ${fmtDateDMY(dash.data.rent_summary.rent_due_date)}` : ""}.`,
        onPress: () => router.push("/resident/pay"),
      });
    }
    (pays.data ?? [])
      .filter((p) => ["SUCCESS", "PAID"].includes((p.status ?? "").toUpperCase()))
      .slice(0, 5)
      .forEach((p) => {
        const dt = p.paid_at ?? p.created_at;
        add({
          id: `rent-paid-${p.id ?? dt}`,
          icon: Wallet,
          tone: "green",
          title: "Rent payment verified",
          body: `${rupees(p.amount)} received${p.payment_mode ? ` via ${p.payment_mode}` : ""}.`,
          date: dt,
          onPress: () => router.push("/resident/pay"),
        });
      });
  }

  // 2. Complaint Solved notifications (respects complaint_solved toggle)
  if (prefs.complaint_solved) {
    (complaints.data ?? [])
      .filter((c) => ["RESOLVED", "CLOSED"].includes((c.status ?? "").toUpperCase()))
      .forEach((c) =>
        add({
          id: `complaint-${c.id}`,
          icon: CheckCircle,
          tone: "green",
          title: "Complaint solved",
          body: c.title,
          date: c.updated_at,
          onPress: () => router.push("/resident/help"),
        }),
      );
  }

  // 3. Food Menu Changes (real snapshot/timestamp diff only — never fabricated)
  if (menuNotif) {
    add({
      id: menuNotif.id,
      icon: ForkKnife,
      tone: "teal",
      title: menuNotif.title,
      body: menuNotif.body,
      date: menuNotif.date,
      onPress: () => router.push("/resident/food"),
    });
  }

  // 4. Notice from Admin (respects admin_notices toggle)
  if (prefs.admin_notices) {
    (news.data ?? []).forEach((a) =>
      add({
        id: `notice-${a.id}`,
        icon: Megaphone,
        tone: "violet",
        title: a.title,
        body: a.content,
        date: a.created_at,
        onPress: () => router.push("/resident"),
      }),
    );
  }

  // 5. KYC status reminder (always shown so resident never loses access)
  const k = portal.data;
  if (k && k.kyc_status !== "VERIFIED" && (!k.kyc_submitted || k.kyc_status === "REJECTED")) {
    add({
      id: "kyc-pending",
      icon: IdentificationCard,
      tone: "blue",
      title: k.kyc_status === "REJECTED" ? "KYC resubmit required" : "KYC pending",
      body: k.days_left != null ? `${k.days_left} day${k.days_left === 1 ? "" : "s"} left to complete KYC.` : "Complete your KYC to keep full access.",
      onPress: () => router.push("/complete-kyc"),
    });
  }

  rows.sort((a, b) => (b.date ?? "9999").localeCompare(a.date ?? "9999"));

  return (
    <Screen onRefresh={reload} refreshing={dash.refreshing}>
      <Header title="Notifications" />
      {!loading && failed ? <View style={{ marginBottom: space(3) }}><ErrorBox message={failed.error!} onRetry={reload} /></View> : null}
      {loading ? <LoadingCards n={3} /> : rows.length ? (
        <View style={{ gap: space(2.5) }}>
          {rows.map((r, i) => (
            <Reveal key={r.id} index={i}>
              <Card onPress={r.onPress} style={{ flexDirection: "row", gap: space(3) }}>
                <IconTile icon={r.icon} tone={r.tone} size={38} />
                <View style={{ flex: 1, gap: 2 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                    <Text style={[type.label, { color: color.ink, flex: 1 }]} numberOfLines={1}>{r.title}</Text>
                    {r.date ? <Text style={[type.small, { color: color.ink3 }]}>{fmtDateDMY(r.date)}</Text> : null}
                  </View>
                  <Body style={{ fontSize: 14 }}>{r.body}</Body>
                </View>
              </Card>
            </Reveal>
          ))}
        </View>
      ) : failed ? null : (
        <Empty
          icon={<Bell size={40} color={color.ink} weight="light" />}
          title="All caught up"
          body="No new notifications right now."
        />
      )}
    </Screen>
  );
}
