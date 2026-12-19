import { router, useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { ArrowRight, Bell, CaretRight, ChatCircleDots, CheckCircle, IdentificationCard, LockKey, Megaphone, QrCode, Receipt, UserCheck, UserPlus, Wallet } from "phosphor-react-native";
import { Image } from "expo-image";
import { Divider, NoPropertyState, PropertyPicker } from "@/components/kit";
import { ActionGrid, CountPill, IconTile, ProgressBar, Springy } from "@/components/motion";
import { Badge, Body, Button, Card, ErrorBox, LoadingCards, Screen, tap } from "@/components/ui";
import { fx } from "@/lib/fx";
import { greeting } from "@/lib/dates";
import { useWide } from "@/lib/layout";
import { useProperties } from "@/lib/owner";
import { useSession } from "@/lib/session";
import { brandBlack, color, onBrandBlack, radius, rupees, space, type, type Tint } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Stats = {
  rooms: number; empty_rooms?: number; beds: number; occupied_beds: number; free_beds: number; occupancy_percent: number | null; residents: number; on_notice: number;
  collected_this_month: number; rent_due: number; open_complaints: number; signups_waiting: number; kyc_to_verify: number; access_paused: number; upi_to_confirm: number;
};
type HomeRow = Stats & { id: string; name: string; city?: string; property_type?: string };
type Overview = { homes: HomeRow[]; totals: Stats & { homes: number }; capacity: { limit: number; used: number; remaining: number } | null };
type IconC = typeof Bell;
type ToDo = { key: keyof Stats; title: (n: number) => string; href: string; icon: IconC; tone: Tint };

const PHOTOS: number[] = [
  require("../../../assets/images/pg_property_04.jpg"),
  require("../../../assets/images/pg_property_07.jpg"),
  require("../../../assets/images/pg_property_09.jpg"),
  require("../../../assets/images/pg_property_05.jpg"),
];

const kind = (t?: string) => (t === "GIRLS" || t === "WOMEN_ONLY" ? "Women only" : t === "MENS" || t === "MEN_ONLY" ? "Men only" : "Co-living");
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/* "new sign-ups to approve" and "rent due" are deliberately left out here — both already have
 * their own dedicated surface on this same Home screen (the Resident Approvals banner, and the
 * rent-collected progress bar), so repeating them in this list was pure duplication. */
const TODOS: ToDo[] = [
  { key: "upi_to_confirm", title: (n) => `${plural(n, "UPI payment", "UPI payments")} to confirm`, href: "/manage/confirm-payments", icon: Wallet, tone: "green" },
  { key: "kyc_to_verify", title: (n) => `${n} KYC ${n === 1 ? "is" : "are"} ready to check`, href: "/owner/residents", icon: IdentificationCard, tone: "blue" },
  { key: "open_complaints", title: (n) => `${plural(n, "open complaint", "open complaints")}`, href: "/manage/complaints", icon: ChatCircleDots, tone: "rose" },
  { key: "access_paused", title: (n) => `${plural(n, "resident's", "residents'")} app access paused`, href: "/owner/residents", icon: LockKey, tone: "sand" },
];

/** One PG at a glance in "Your PGs". Tapping it focuses the whole app on that PG. */
function HomeCard({ h, onPress, width, photo }: { h: HomeRow; onPress: () => void; width: number | `${number}%`; photo: number }) {
  const todo = h.signups_waiting + h.kyc_to_verify + h.upi_to_confirm + h.open_complaints + h.access_paused;
  return (
    <Springy fx="hover" onPress={() => { tap(); onPress(); }} accessibilityLabel={`Open ${h.name}`} scaleTo={0.985}
      style={{ width, backgroundColor: color.card, borderRadius: radius.lg, overflow: "hidden", borderWidth: 1, borderColor: color.line }}>
      <Image source={photo} style={{ height: 96, backgroundColor: color.cream }} contentFit="cover" transition={200} accessible={false} />
      <View style={{ padding: space(3.5), gap: space(2.5) }}>
        <View>
          <Text style={[type.label, { color: color.ink, fontSize: 15 }]} numberOfLines={1}>{h.name}</Text>
          <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{kind(h.property_type)}, {h.rooms} rooms</Text>
        </View>
        <View style={{ gap: space(1.5) }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
            <Text style={[type.small, { color: color.ink2 }]}>{h.occupied_beds} of {h.beds} beds</Text>
            <Text style={[type.small, { color: color.ink, fontWeight: "600" }]}>{Math.round(h.occupancy_percent ?? 0)}%</Text>
          </View>
          <ProgressBar pct={h.occupancy_percent} />
        </View>
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(2) }}>
          <Text style={[type.small, { color: h.rent_due ? color.bad : color.ok, fontWeight: "600" }]} numberOfLines={1}>{h.rent_due ? `${rupees(h.rent_due)} due` : "No rent due"}</Text>
          {todo ? <Badge label={`${todo} to do`} tone="warn" /> : null}
        </View>
      </View>
    </Springy>
  );
}

function SectionHead({ title, count, action }: { title: string; count?: number; action?: { label: string; onPress: () => void } }) {
  return (
    <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginTop: space(7), marginBottom: space(3) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
        <Text style={[type.h2, { color: color.ink }]} accessibilityRole="header">{title}</Text>
        {count ? <CountPill n={count} tone="amber" /> : null}
      </View>
      {action ? (
        <Pressable {...fx("press")} accessibilityRole="link" onPress={() => { tap(); action.onPress(); }} hitSlop={10} style={{ flexDirection: "row", alignItems: "center", gap: 4 }}>
          <Text style={[type.label, { color: color.accent }]}>{action.label}</Text>
          <ArrowRight size={14} color={color.accent} weight="bold" />
        </Pressable>
      ) : null}
    </View>
  );
}

export default function Home() {
  const { me } = useSession();
  const wide = useWide();
  const { current, setCurrent } = useProperties();
  const [scope, setScope] = useState<string>("all");
  const ov = useData<Overview>("/reports/homes");
  const unread = useData<{ unread_count: number }>("/notifications/unread-count");
  const r1 = ov.reload, r2 = unread.reload;
  useFocusEffect(useCallback(() => { r1(); r2(); }, [r1, r2]));

  const homes = ov.data?.homes ?? [];
  const one = scope === "all" ? null : homes.find((h) => h.id === scope) ?? null;
  const s: Stats | null = one ?? ov.data?.totals ?? null;
  const bells = unread.data?.unread_count ?? 0;
  const focus = (id: string) => { setScope(id); setCurrent(id); };
  /** Opens a screen, selecting the given PG first. */
  const go = (href: string, id?: string) => { if (id) setCurrent(id); router.push(href as never); };

  /** Those screens show one PG at a time: keep the selected one if it has something waiting, else pick one that has. */
  const whereWaiting = (key: keyof Stats) => {
    if (one) return one.id;
    const places = homes.filter((h) => (h[key] as number) > 0);
    return (places.find((h) => h.id === current) ?? places[0])?.id;
  };

  const todos = s ? TODOS.filter((t) => (s[t.key] as number) > 0).map((t) => {
    const places = one ? [one] : homes.filter((h) => (h[t.key] as number) > 0);
    return { ...t, n: s[t.key] as number, places };
  }) : [];
  const billed = s ? s.collected_this_month + s.rent_due : 0;
  const collectedPct = billed ? Math.round((s!.collected_this_month / billed) * 100) : 0;

  const onboard = () => go("/manage/add-resident", one?.id);
  const quick = [
    { icon: Receipt, label: "Record payment", onPress: () => go("/owner/money?tab=dues", one?.id) },
    { icon: UserPlus, label: "Onboard", onPress: onboard },
    { icon: QrCode, label: "Join QR", onPress: () => go("/manage/join-qr", one?.id) },
    { icon: Megaphone, label: "Notice", onPress: () => go("/manage/announcements", one?.id) },
  ];

  const firstName = me?.full_name?.split(" ")[0] ?? "Owner";
  const today = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });

  const header = (
    <View style={{ marginTop: space(3), marginBottom: space(4), flexDirection: "row", alignItems: "center", gap: space(3) }}>
      <View style={{ flex: 1 }}>
        <Text style={[type.small, { color: color.ink3 }]}>{today}</Text>
        <Text style={[type.h1, { color: color.ink }]} accessibilityRole="header" numberOfLines={1}>{greeting()}, {firstName}</Text>
      </View>
      {wide ? <Button title="Add resident" icon={<UserPlus size={18} color={color.onAccent} weight="bold" />} onPress={onboard} style={{ alignSelf: "center" }} /> : null}
      <Springy fx="hover" onPress={() => { tap(); router.push("/manage/notifications"); }} accessibilityLabel={`Alerts${bells ? `, ${bells} new` : ""}`} scaleTo={0.95}
        style={{ width: 44, height: 44, borderRadius: radius.md, backgroundColor: color.card, alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: color.line }}>
        <Bell size={20} color={color.ink} />
        {bells ? (
          <View style={{ position: "absolute", top: -5, right: -5, minWidth: 18, height: 18, borderRadius: 9, backgroundColor: color.bad, alignItems: "center", justifyContent: "center", paddingHorizontal: 4 }}>
            <Text style={{ color: color.card, fontSize: 11, fontWeight: "700" }}>{bells > 9 ? "9+" : bells}</Text>
          </View>
        ) : null}
      </Springy>
    </View>
  );

  const big = { fontSize: wide ? 44 : 38, lineHeight: wide ? 50 : 44, fontWeight: "700" as const, letterSpacing: -1.4, fontVariant: ["tabular-nums" as const] };
  const hero = s ? (
    <Springy fx="press" onPress={() => { tap(); go("/owner/rooms", one?.id); }} scaleTo={0.99} accessibilityLabel="Open rooms and beds"
      style={{ flex: wide ? 1 : undefined, backgroundColor: brandBlack, borderRadius: radius.lg, padding: space(wide ? 6 : 4.5), gap: space(4), justifyContent: "space-between" }}>
      <View>
        <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
          <Text style={[type.label, { color: "#ffffffcc" }]}>Beds filled</Text>
          <Text style={[type.label, { color: "#9fd9b8" }]}>{Math.round(s.occupancy_percent ?? 0)}% full</Text>
        </View>
        <Text style={[big, { color: onBrandBlack }]}>{s.occupied_beds}<Text style={{ fontSize: 22, color: "#ffffff99", letterSpacing: -0.5 }}> of {s.beds}</Text></Text>
      </View>
      <ProgressBar pct={s.occupancy_percent} dark />
      <View style={{ flexDirection: "row" }}>
        {([["Beds free", s.free_beds], ["Rooms empty", s.empty_rooms ?? 0], ["Residents", s.residents]] as const).map(([l, v], i) => (
          <View key={l} style={{ flex: 1, paddingLeft: i ? space(3.5) : 0, borderLeftWidth: i ? 1 : 0, borderLeftColor: "#ffffff26" }}>
            <Text style={{ fontSize: 20, lineHeight: 26, fontWeight: "700", color: onBrandBlack, fontVariant: ["tabular-nums"] }}>{v}</Text>
            <Text style={[type.small, { color: "#ffffffb8" }]} numberOfLines={1}>{l}</Text>
          </View>
        ))}
      </View>
    </Springy>
  ) : null;

  const money = s ? (
    <Card onPress={() => go("/owner/money?tab=dues", one?.id)} style={{ flex: wide ? 1 : undefined, gap: space(4), padding: space(wide ? 6 : 4.5), justifyContent: "space-between" }}>
      <View>
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
          <Text style={[type.label, { color: color.ink2 }]}>Rent collected this month</Text>
          <CaretRight size={16} color={color.ink3} />
        </View>
        <Text style={[big, { color: color.ink }]} numberOfLines={1} adjustsFontSizeToFit>{rupees(s.collected_this_month)}</Text>
      </View>
      <ProgressBar pct={collectedPct} />
      <View style={{ flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between" }}>
        <View>
          <Text style={{ fontSize: 20, lineHeight: 26, fontWeight: "700", color: s.rent_due ? color.bad : color.ink, fontVariant: ["tabular-nums"] }}>{rupees(s.rent_due)}</Text>
          <Text style={[type.small, { color: color.ink3 }]}>Still due</Text>
        </View>
        <Text style={[type.small, { color: color.ink3 }]}>{billed ? `${collectedPct}% collected` : "No rent billed yet"}</Text>
      </View>
    </Card>
  ) : null;

  const approvals = s ? (
    <Card onPress={() => go("/manage/approvals", whereWaiting("signups_waiting"))} style={{ flexDirection: "row", alignItems: "center", gap: space(3), ...(s.signups_waiting ? { borderColor: color.accent } : null) }}>
      <IconTile icon={UserCheck} tone="green" size={40} />
      <View style={{ flex: 1 }}>
        <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>Resident approvals</Text>
        <Text style={[type.small, { color: color.ink3 }]}>{s.signups_waiting ? `${plural(s.signups_waiting, "person has", "people have")} signed up and need a bed` : "No new sign-ups waiting"}</Text>
      </View>
      {s.signups_waiting ? <Badge label={`${s.signups_waiting} pending`} tone="warn" /> : null}
      <CaretRight size={16} color={color.ink3} />
    </Card>
  ) : null;

  const attention = todos.length ? (
    <Card style={{ paddingVertical: space(1) }}>
      {todos.map((t, i) => (
        <View key={t.key}>{i ? <Divider /> : null}
          <Pressable {...fx("press")} accessibilityRole="button" onPress={() => { tap(); go(t.href, whereWaiting(t.key)); }}
            style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), minHeight: 60 }}>
            <IconTile icon={t.icon} tone={t.tone} size={36} />
            <View style={{ flex: 1 }}>
              <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{t.title(t.n)}</Text>
              {!one && homes.length > 1 ? <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{t.places.map((p) => p.name).join(", ")}</Text> : null}
            </View>
            <CaretRight size={16} color={color.ink3} />
          </Pressable>
        </View>
      ))}
    </Card>
  ) : (
    <Card style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
      <CheckCircle size={22} color={color.ok} weight="fill" />
      <Body style={{ flex: 1 }}>All caught up. Nothing needs you right now.</Body>
    </Card>
  );

  const pgs = !one && homes.length > 1 ? (
    wide ? (
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(3) }}>
        {homes.map((h, i) => <View key={h.id} style={{ width: "24%" }}><HomeCard h={h} onPress={() => focus(h.id)} width="100%" photo={PHOTOS[i % PHOTOS.length]} /></View>)}
      </View>
    ) : (
      <ScrollView horizontal showsHorizontalScrollIndicator={false} snapToInterval={252} decelerationRate="fast"
        style={{ marginHorizontal: -space(5) }} contentContainerStyle={{ gap: space(3), paddingHorizontal: space(5) }}>
        {homes.map((h, i) => <HomeCard key={h.id} h={h} onPress={() => focus(h.id)} width={240} photo={PHOTOS[i % PHOTOS.length]} />)}
      </ScrollView>
    )
  ) : null;

  return (
    <Screen onRefresh={() => { r1(); r2(); }} refreshing={ov.refreshing}>
      {header}

      {homes.length > 1 ? (
        <PropertyPicker props={[{ id: "all", name: `All ${homes.length} PGs` }, ...homes]} value={scope} onChange={(id) => (id === "all" ? setScope("all") : focus(id))} />
      ) : null}

      {ov.loading && !ov.data ? <LoadingCards /> : ov.error && !ov.data && !ov.isEmptyError ? <ErrorBox message={ov.error} onRetry={ov.reload} /> : (ov.isEmptyError || (ov.data && homes.length === 0)) ? (
        <NoPropertyState title="Welcome! Add your first PG" body="Create your first PG property to set up rooms, add residents, and track rent." />
      ) : s && (
        <View>
          <View style={{ flexDirection: wide ? "row" : "column", gap: space(3) }}>
            {hero}
            {money}
          </View>
          <View style={{ marginTop: space(3), gap: space(3) }}>
            {approvals}
            <ActionGrid items={quick} />
          </View>
          <SectionHead title="Needs your attention" count={todos.length} />
          {attention}
          {pgs ? <><SectionHead title="Your PGs" action={{ label: "Manage", onPress: () => go("/manage/properties") }} />{pgs}</> : null}
        </View>
      )}
    </Screen>
  );
}
