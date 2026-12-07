import { router, useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import {
  Bed, Bell, Buildings, ChatCircleDots, DoorOpen, IdentificationCard, LockKey, Megaphone,
  ArrowRight, ArrowUpRight, QrCode, Receipt, TrendUp, UserCheck, UserPlus, Users, Wallet, WarningCircle,
} from "phosphor-react-native";
import { Image } from "expo-image";
import { Chip, Ring, useTween } from "@/components/charts";
import { Divider, NoPropertyState } from "@/components/kit";
import { ActionGrid, CountPill, CountUp, Fab, IconTile, ProgressBar, Reveal, Sheet, Springy } from "@/components/motion";
import { Badge, Body, Card, ErrorBox, LoadingCards, Screen, tap } from "@/components/ui";
import { fx, WEB } from "@/lib/fx";
import { greeting } from "@/lib/dates";
import { useWide } from "@/lib/layout";
import { useProperties } from "@/lib/owner";
import { useSession } from "@/lib/session";
import { brandBlack, color, onBrandBlack, radius, rupees, shadow, space, type, type Tint } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Stats = {
  rooms: number; empty_rooms?: number; beds: number; occupied_beds: number; free_beds: number; occupancy_percent: number | null; residents: number; on_notice: number;
  collected_this_month: number; rent_due: number; open_complaints: number; signups_waiting: number; kyc_to_verify: number; access_paused: number; upi_to_confirm: number;
};
type HomeRow = Stats & { id: string; name: string; city?: string; property_type?: string };
type Overview = { homes: HomeRow[]; totals: Stats & { homes: number }; capacity: { limit: number; used: number; remaining: number } | null };
type IconC = typeof Bell;
type ToDo = { key: keyof Stats; title: (n: number) => string; href: string; icon: IconC; tone: Tint };

const HERO_PHOTO = require("../../../assets/images/pg_property_01.jpg");
const PHOTOS: number[] = [
  require("../../../assets/images/pg_property_04.jpg"),
  require("../../../assets/images/pg_property_07.jpg"),
  require("../../../assets/images/pg_property_09.jpg"),
  require("../../../assets/images/pg_property_05.jpg"),
];

const kind = (t?: string) => (t === "WOMEN_ONLY" ? "Women only" : t === "MEN_ONLY" ? "Men only" : "Co-living");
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

function MiniStat({ icon: I, value, label }: { icon: IconC; value: number; label: string }) {
  return (
    <View {...fx("smoke")} style={{ flex: 1, gap: 2, backgroundColor: "#ffffff10", borderRadius: radius.md, paddingVertical: space(3), paddingHorizontal: space(3), borderWidth: 1, borderColor: "#ffffff14" }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
        <I size={16} color="#ffffffaa" weight="fill" />
        <CountUp value={value} style={{ fontSize: 20, fontWeight: "700", color: onBrandBlack }} />
      </View>
      <Text style={[type.small, { color: "#ffffff88" }]}>{label}</Text>
    </View>
  );
}

/** One PG at a glance in "Your PGs". Tapping it focuses the whole app on that PG. */
function HomeCard({ h, onPress, width, photo }: { h: HomeRow; onPress: () => void; width: number | `${number}%`; photo: number }) {
  const todo = h.signups_waiting + h.kyc_to_verify + h.upi_to_confirm + h.open_complaints + h.access_paused;
  return (
    <Springy fx="tilt lift spot" onPress={() => { tap(); onPress(); }} accessibilityLabel={`Open ${h.name}`} scaleTo={0.97}
      style={[{ width, backgroundColor: color.card, borderRadius: radius.lg, overflow: "hidden", borderWidth: 1, borderColor: color.line }, shadow]}>
      <View style={{ height: 132, backgroundColor: color.cream }}>
        <Image source={photo} style={{ flex: 1 }} contentFit="cover" transition={400} accessible={false} />
        <View style={{ position: "absolute", top: space(3), right: space(3) }}>
          <View {...fx("glass")} style={{ borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4, backgroundColor: color.card }}>
            <Text style={[type.small, { color: todo ? color.warn : color.ok, fontWeight: "700" }]}>{todo ? `${todo} to do` : "All good"}</Text>
          </View>
        </View>
      </View>
      <View style={{ padding: space(4), gap: space(3) }}>
        <View>
          <Text style={[type.label, { color: color.ink, fontSize: 16 }]} numberOfLines={1}>{h.name}</Text>
          <Body muted style={{ fontSize: 13 }}>{kind(h.property_type)}{h.city ? ` · ${h.city}` : ""} · {h.rooms} rooms</Body>
        </View>
        <View style={{ gap: space(1.5) }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "baseline" }}>
            <Text style={{ fontSize: 22, fontWeight: "700", letterSpacing: -0.6, color: color.ink }}>{h.occupied_beds}<Text style={{ fontSize: 14, color: color.ink3 }}> / {h.beds} beds</Text></Text>
            <Text style={[type.label, { color: color.ink }]}>{Math.round(h.occupancy_percent ?? 0)}%</Text>
          </View>
          <ProgressBar pct={h.occupancy_percent} tone={color.accent} />
        </View>
        <View style={{ flexDirection: "row", gap: space(3) }}>
          <View style={{ flex: 1 }}><Text style={[type.label, { color: color.ok }]}>{rupees(h.collected_this_month)}</Text><Body muted style={{ fontSize: 12 }}>Collected</Body></View>
          <View style={{ flex: 1 }}><Text style={[type.label, { color: h.rent_due ? color.bad : color.ink }]}>{rupees(h.rent_due)}</Text><Body muted style={{ fontSize: 12 }}>Rent due</Body></View>
        </View>
      </View>
    </Springy>
  );
}

function SectionHead({ title, count, action }: { title: string; count?: number; action?: { label: string; onPress: () => void } }) {
  return (
    <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginTop: space(7), marginBottom: space(3) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
        <Text style={[type.h2, { color: color.ink }]}>{title}</Text>
        {count ? <CountPill n={count} tone="amber" /> : null}
      </View>
      {action ? (
        <Pressable {...fx("press")} onPress={() => { tap(); action.onPress(); }} hitSlop={8} style={{ flexDirection: "row", alignItems: "center", gap: 4 }}>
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
  const { setCurrent } = useProperties();
  const [scope, setScope] = useState<string>("all");
  const [sheet, setSheet] = useState(false);
  const ov = useData<Overview>("/reports/homes");
  const unread = useData<{ unread_count: number }>("/notifications/unread-count");
  const r1 = ov.reload, r2 = unread.reload;
  useFocusEffect(useCallback(() => { r1(); r2(); }, [r1, r2]));

  const homes = ov.data?.homes ?? [];
  const one = scope === "all" ? null : homes.find((h) => h.id === scope) ?? null;
  const s: Stats | null = one ?? ov.data?.totals ?? null;
  const bells = unread.data?.unread_count ?? 0;
  const focus = (id: string) => { setScope(id); setCurrent(id); };
  /** Opens a screen; if the to-do belongs to just one PG, that PG is selected first. */
  const go = (href: string, id?: string) => { setSheet(false); if (id) setCurrent(id); router.push(href as never); };

  const todos = s ? TODOS.filter((t) => (s[t.key] as number) > 0).map((t) => {
    const places = one ? [one] : homes.filter((h) => (h[t.key] as number) > 0);
    return { ...t, n: s[t.key] as number, places };
  }) : [];
  const billed = s ? s.collected_this_month + s.rent_due : 0;
  const collectedPct = billed ? Math.round((s!.collected_this_month / billed) * 100) : 0;

  const onboard = () => go("/manage/add-resident", one?.id);
  const ringP = useTween(`${scope}:${collectedPct}`, 1100);
  const quick = [
    { icon: Receipt, label: "Record payment", tone: "green" as Tint, onPress: () => go("/owner/money?tab=dues", one?.id) },
    { icon: UserPlus, label: "Onboard", tone: "violet" as Tint, onPress: onboard },
    { icon: QrCode, label: "Join QR", tone: "blue" as Tint, onPress: () => go("/manage/join-qr", one?.id) },
    { icon: Megaphone, label: "Notice", tone: "amber" as Tint, onPress: () => go("/manage/announcements", one?.id) },
  ];
  const more = [
    { icon: UserPlus, label: "Add resident", tone: "violet" as Tint, onPress: onboard },
    ...quick,
    { icon: Bed, label: "Add room", tone: "teal" as Tint, onPress: () => go("/manage/room/new", one?.id) },
    { icon: TrendUp, label: "Finance", tone: "rose" as Tint, onPress: () => go("/manage/finance", one?.id) },
    { icon: ChatCircleDots, label: "Complaints", tone: "sand" as Tint, onPress: () => go("/manage/complaints", one?.id) },
    { icon: Buildings, label: "Your PGs", tone: "sand" as Tint, onPress: () => go("/manage/properties") },
  ];

  const firstName = me?.full_name?.split(" ")[0] ?? "Owner";
  const today = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });

  const bell = (
    <Springy fx="lift" onPress={() => { tap(); router.push("/manage/notifications"); }} accessibilityLabel={`Alerts${bells ? `, ${bells} new` : ""}`} scaleTo={0.9}
      style={[{ width: 46, height: 46, borderRadius: 23, backgroundColor: color.card, alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: color.line }, shadow]}>
      <Bell size={22} color={color.ink} weight={bells ? "fill" : "regular"} />
      {bells ? (
        <View style={{ position: "absolute", top: 3, right: 3, minWidth: 18, height: 18, borderRadius: 9, backgroundColor: color.bad, alignItems: "center", justifyContent: "center", paddingHorizontal: 4, borderWidth: 2, borderColor: color.card }}>
          <Text style={{ color: "#fff", fontSize: 10, fontWeight: "800" }}>{bells > 9 ? "9+" : bells}</Text>
        </View>
      ) : null}
    </Springy>
  );

  const header = (
    <Reveal>
      <View style={{ marginTop: space(wide ? 2 : 4), marginBottom: space(wide ? 7 : 5), flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between", gap: space(4) }}>
        <View style={{ flex: 1 }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), marginBottom: space(2) }}>
            <View {...fx("pulse")} style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: color.accent }} />
            <Text style={[type.small, { color: color.ink3, fontWeight: "600", letterSpacing: 0.2 }]}>{today}</Text>
          </View>
          <Text style={{ fontSize: wide ? 46 : 32, lineHeight: wide ? 50 : 36, fontWeight: "700", letterSpacing: wide ? -2 : -1.2, color: color.ink }}>
            {greeting()}, <Text style={{ color: color.accent }}>{firstName}</Text>.
          </Text>
          {wide && s ? (
            <Body muted style={{ marginTop: space(2), maxWidth: 560 }}>
              {todos.length ? `${plural(todos.reduce((a, t) => a + t.n, 0), "thing needs", "things need")} you today. Everything else is running on its own.` : "Everything is running smoothly. Nothing needs you right now."}
            </Body>
          ) : null}
        </View>
        <View style={{ flexDirection: "row", gap: space(2), alignItems: "center" }}>
          {wide ? (
            <Springy fx="sheen lift" onPress={() => { tap(); onboard(); }} accessibilityLabel="Add resident"
              style={{ height: 46, paddingHorizontal: space(5), borderRadius: 23, backgroundColor: color.ink, flexDirection: "row", alignItems: "center", gap: space(2) }}>
              <UserPlus size={18} color={color.bg} weight="bold" />
              <Text style={[type.label, { color: color.bg }]}>Add resident</Text>
            </Springy>
          ) : null}
          {bell}
        </View>
      </View>
    </Reveal>
  );

  const hero = s ? (
    <Springy fx="spot glow lift" onPress={() => { tap(); go("/owner/rooms", one?.id); }} scaleTo={0.985} accessibilityLabel="Open rooms and beds"
      style={{ backgroundColor: brandBlack, borderRadius: radius.lg + 4, overflow: "hidden", minHeight: wide ? 330 : 0, flex: wide ? 1 : undefined }}>
      <View style={{ position: "absolute", top: 0, bottom: 0, right: 0, width: wide ? "52%" : "100%" }}>
        <View {...fx("parallax")} style={{ position: "absolute", top: "-6%", bottom: "-6%", left: 0, right: 0 }}>
          <Image source={HERO_PHOTO} style={{ flex: 1, opacity: wide ? 0.9 : 0.32 }} contentFit="cover" transition={500} accessible={false} />
        </View>
        <View style={{ position: "absolute", inset: 0, ...(WEB ? { backgroundImage: `linear-gradient(90deg, ${brandBlack} 0%, rgba(18,19,16,.65) 38%, rgba(18,19,16,.05) 100%)` } : { backgroundColor: "rgba(18,19,16,.35)" }) } as object} />
      </View>
      <View style={{ padding: space(wide ? 7 : 5), gap: space(3), maxWidth: wide ? "62%" : undefined, flex: 1, justifyContent: "space-between" }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
          <View {...fx("smoke")} style={{ backgroundColor: "#ffffff1a", borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 5, borderWidth: 1, borderColor: "#ffffff22" }}>
            <Text style={[type.small, { color: onBrandBlack, fontWeight: "600" }]}>{one ? one.name : homes.length > 1 ? `All ${homes.length} PGs` : homes[0]?.name ?? "Occupancy"}</Text>
          </View>
          <CountUp value={s.occupancy_percent ?? 0} format={(n) => `${Math.round(n)}% full`} style={[type.small, { color: "#9fd4b1", fontWeight: "700" }]} />
        </View>
        <View>
          <Text style={[type.small, { color: "#ffffff88", marginBottom: space(1) }]}>Beds filled</Text>
          <View style={{ flexDirection: "row", alignItems: "baseline" }}>
            <CountUp value={s.occupied_beds} style={{ fontSize: wide ? 88 : 56, lineHeight: wide ? 90 : 60, fontWeight: "700", letterSpacing: wide ? -4.5 : -2.5, color: onBrandBlack }} />
            <Text style={{ fontSize: wide ? 28 : 22, fontWeight: "600", color: "#ffffff55", letterSpacing: -0.8 }}> / {s.beds}</Text>
          </View>
        </View>
        <View style={{ gap: space(4) }}>
          <ProgressBar pct={s.occupancy_percent} dark tone="#9fd4b1" />
          <View style={{ flexDirection: "row", gap: space(2) }}>
            <MiniStat icon={Bed} value={s.free_beds} label="Beds free" />
            <MiniStat icon={Users} value={s.residents} label="Residents" />
            <MiniStat icon={DoorOpen} value={s.empty_rooms ?? 0} label="Rooms empty" />
          </View>
        </View>
      </View>
    </Springy>
  ) : null;

  const money = s ? (
    <Card onPress={() => go("/owner/money?tab=dues", one?.id)} style={{ gap: space(4), flex: wide ? 1 : undefined }}>
      <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
        <Text style={[type.label, { color: color.ink }]}>Rent this month</Text>
        <ArrowUpRight size={18} color={color.ink3} />
      </View>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(5) }}>
        <Ring value={billed ? collectedPct : null} label="" progress={ringP} size={wide ? 104 : 92} tone={color.accent} />
        <View style={{ flex: 1, gap: space(3) }}>
          <View>
            <Text style={[type.small, { color: color.ink3, fontWeight: "600" }]}>Collected</Text>
            <CountUp value={s.collected_this_month} format={rupees} style={{ fontSize: 24, fontWeight: "700", letterSpacing: -0.8, color: color.ok }} />
          </View>
          <View>
            <Text style={[type.small, { color: color.ink3, fontWeight: "600" }]}>Still due</Text>
            <CountUp value={s.rent_due} format={rupees} style={{ fontSize: 20, fontWeight: "700", letterSpacing: -0.6, color: s.rent_due ? color.bad : color.ink }} />
          </View>
        </View>
      </View>
      <Body muted style={{ fontSize: 13 }}>{billed ? "Tap to see who still owes" : "No rent billed yet this month"}</Body>
    </Card>
  ) : null;

  const approvals = s ? (
    <Card onPress={() => go("/manage/approvals", one?.id)} style={{ flexDirection: "row", alignItems: "center", gap: space(4) }}>
      <View style={{ width: 48, height: 48, borderRadius: 15, backgroundColor: color.accent, alignItems: "center", justifyContent: "center" }}>
        <UserCheck size={24} color="#fff" weight="bold" />
      </View>
      <View style={{ flex: 1, gap: 2 }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), flexWrap: "wrap" }}>
          <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>Resident approvals</Text>
          {s.signups_waiting ? <Badge label={`${s.signups_waiting} waiting`} tone="warn" /> : null}
        </View>
        <Body muted style={{ fontSize: 13 }}>New sign-ups from your join link or QR code.</Body>
      </View>
      <ArrowRight size={20} color={color.ink2} weight="bold" />
    </Card>
  ) : null;

  const attention = todos.length ? (
    <Card style={{ paddingVertical: space(1) }}>
      {todos.map((t, i) => (
        <View key={t.key}>{i ? <Divider /> : null}
          <Pressable {...fx("press")} accessibilityRole="button" onPress={() => { tap(); go(t.href, one?.id ?? (t.places.length === 1 ? t.places[0].id : undefined)); }}
            style={({ pressed }) => ({ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3.5), opacity: pressed ? 0.6 : 1 })}>
            <IconTile icon={t.icon} tone={t.tone} size={40} />
            <View style={{ flex: 1 }}>
              <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{t.title(t.n)}</Text>
              {!one && homes.length > 1 ? <Text style={[type.small, { color: color.ink3, marginTop: 2 }]} numberOfLines={1}>{t.places.length > 2 ? `${t.places.length} PGs · ${t.places.map((p) => p.name).join(", ")}` : t.places.map((p) => p.name).join(", ")}</Text> : null}
            </View>
            {t.key !== "rent_due" ? <CountPill n={t.n} tone={t.tone} /> : <WarningCircle size={20} color={color.warn} weight="fill" />}
          </Pressable>
        </View>
      ))}
    </Card>
  ) : (
    <Card tone="cream" style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
      <IconTile icon={UserCheck} tone="green" size={40} />
      <Body style={{ flex: 1 }}>All caught up. Nothing needs you right now.</Body>
    </Card>
  );

  const pgs = !one && homes.length > 1 ? (
    wide ? (
      <View style={{ gap: space(3) }}>
        {homes.map((h, i) => <View key={h.id} {...fx("rise")}><HomeCard h={h} onPress={() => focus(h.id)} width="100%" photo={PHOTOS[i % PHOTOS.length]} /></View>)}
      </View>
    ) : (
      <ScrollView horizontal showsHorizontalScrollIndicator={false} snapToInterval={292} decelerationRate="fast"
        style={{ marginHorizontal: -space(5) }} contentContainerStyle={{ gap: space(3), paddingHorizontal: space(5), paddingBottom: space(3) }}>
        {homes.map((h, i) => <Reveal key={h.id} index={i}><HomeCard h={h} onPress={() => focus(h.id)} width={280} photo={PHOTOS[i % PHOTOS.length]} /></Reveal>)}
      </ScrollView>
    )
  ) : null;

  return (
    <Screen onRefresh={() => { r1(); r2(); }} refreshing={ov.refreshing}
      overlay={wide ? null : (
        <>
          <Fab onPress={() => setSheet(true)} />
          <Sheet open={sheet} onClose={() => setSheet(false)} title="Quick actions"><ActionGrid items={more} /></Sheet>
        </>
      )}>
      {header}

      {homes.length > 1 ? (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: space(2), paddingBottom: space(5) }}>
          <Chip on={scope === "all"} onPress={() => { tap(); setScope("all"); }}>{`All PGs (${homes.length})`}</Chip>
          {homes.map((h) => <Chip key={h.id} on={scope === h.id} onPress={() => { tap(); focus(h.id); }}>{h.name}</Chip>)}
        </ScrollView>
      ) : null}

      {ov.loading && !ov.data ? <LoadingCards /> : ov.error && !ov.data && !ov.isEmptyError ? <ErrorBox message={ov.error} onRetry={ov.reload} /> : (ov.isEmptyError || (ov.data && homes.length === 0)) ? (
        <NoPropertyState title="Welcome! Add your first PG" body="Create your first PG property to set up rooms, add residents, and track rent." />
      ) : s && (
        <View key={scope}>
          {wide ? (
            <View style={{ flexDirection: "row", gap: space(4) }}>
              <Reveal index={0} style={{ flex: 1.7 }}>{hero}</Reveal>
              <View style={{ flex: 1, gap: space(4) }}>
                <Reveal index={1} style={{ flex: 1 }}>{money}</Reveal>
                <Reveal index={2}>{approvals}</Reveal>
              </View>
            </View>
          ) : (
            <>
              <Reveal index={0}>{hero}</Reveal>
              <Reveal index={1} style={{ marginTop: space(3) }}>{money}</Reveal>
              <Reveal index={2} style={{ marginTop: space(3) }}>{approvals}</Reveal>
            </>
          )}

          <Reveal index={3} style={{ marginTop: space(wide ? 5 : 4) }}>
            <ActionGrid items={quick} columns={4} />
          </Reveal>

          {wide ? (
            <View style={{ flexDirection: "row", gap: space(5), marginTop: space(4), alignItems: "flex-start" }}>
              <View {...fx("rise")} style={{ flex: 1.35 }}>
                <SectionHead title="Needs your attention" count={todos.length} />
                {attention}
              </View>
              <View {...fx("rise")} style={{ flex: 1 }}>
                <SectionHead title={pgs ? "Your PGs" : "Your property"} action={{ label: "Manage", onPress: () => go("/manage/properties") }} />
                {pgs ?? (homes[0] ? <HomeCard h={homes[0]} onPress={() => go("/owner/rooms", homes[0].id)} width="100%" photo={PHOTOS[0]} /> : null)}
              </View>
            </View>
          ) : (
            <>
              <SectionHead title="Needs your attention" count={todos.length} />
              <Reveal index={3}>{attention}</Reveal>
              {pgs ? <><SectionHead title="Your PGs" />{pgs}</> : null}
            </>
          )}
          <View style={{ height: space(16) }} />
        </View>
      )}
    </Screen>
  );
}
