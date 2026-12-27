import { router, useFocusEffect } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { AppState, Pressable, Text, View } from "react-native";
import {
  Bed, Bell, BowlFood, ClockCountdown, Coffee, CookingPot,
  IdentificationCard, Megaphone, Moon, Phone, QrCode, Sun, Wallet, Wrench,
} from "@/components/icons";
import { Brand } from "@/components/brand";
import { Avatar } from "@/components/kit";
import { CountUp, IconTile, Reveal, Springy } from "@/components/motion";
import { Badge, Body, Button, Card, ErrorBox, H2, LoadingCards, Screen, tap } from "@/components/ui";
import { fmtDate, fmtDateDMY, todayKey } from "@/lib/dates";
import { t, useI18n } from "@/lib/i18n";
import { scheduledMealSlot } from "@/lib/meals";
import { useProtectedImage } from "@/lib/owner";
import { color, onBrandBlack, radius, rupees, space, type, type Tint } from "@/lib/theme";
import { useData } from "@/lib/use-data";
import { useWide } from "@/lib/layout";
import { fx } from "@/lib/fx";

type Dashboard = {
  resident_info: { full_name: string; avatar_url?: string | null };
  stay_details: { property_name: string; room_number?: string; bed_number?: string; floor_number?: number | null; living_since?: string | null; monthly_rent: number };
  rent_summary: { outstanding_dues: number; rent_due_date?: string; current_rent_amount: number };
};
type Meal = { meal_type: string; dishes: string[]; start_time?: string; end_time?: string };
type Menu = { menu_by_day: Record<string, Meal[]> };
type Announcement = { id: string; title: string; content: string; created_at: string };

const MEAL_ICON: Record<string, [typeof Sun, Tint]> = {
  BREAKFAST: [Coffee, "amber"],
  LUNCH: [Sun, "green"],
  SNACKS: [CookingPot, "rose"],
  DINNER: [Moon, "violet"],
};

function daysUntil(d?: string) {
  if (!d) return null;
  const a = new Date();
  a.setHours(0, 0, 0, 0);
  const b = new Date(`${d.slice(0, 10)}T00:00:00`);
  return Math.round((b.getTime() - a.getTime()) / 86_400_000);
}
const dueText = (n: number | null) =>
  n === null ? null : n === -1 ? t("home.dayLate") : n < 0 ? t("home.daysLate", { n: -n }) : n === 0 ? t("home.dueToday") : n === 1 ? t("home.dueTomorrow") : t("home.dueIn", { n });
const greeting = () => {
  const h = new Date().getHours();
  return h < 12 ? t("home.morning") : h < 17 ? t("home.afternoon") : t("home.evening");
};

export default function Home() {
  useI18n(); // re-render on a language change (this screen also uses the plain `t` helpers above)
  const dash = useData<Dashboard>("/resident/dashboard");
  const menu = useData<Menu>("/resident/food-menu");
  const news = useData<Announcement[]>("/announcements/resident");
  const portal = useData<{ kyc_status: string; kyc_submitted: boolean; days_left: number | null; kyc_notes?: string | null }>("/resident/portal");
  const reload = () => { dash.reload(); menu.reload(); news.reload(); portal.reload(); };
  const rd = dash.reload, rp = portal.reload;
  useFocusEffect(useCallback(() => { rd(); rp(); }, [rd, rp]));

  const [clock, setClock] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setClock(new Date()), 30_000);
    const sub = AppState.addEventListener("change", (st) => {
      if (st === "active") setClock(new Date());
    });
    return () => { clearInterval(id); sub.remove(); };
  }, []);

  const wide = useWide();
  const k = portal.data;
  const kycTodo = !!k && k.kyc_status !== "VERIFIED" && (!k.kyc_submitted || k.kyc_status === "REJECTED");
  const kycWaiting = !!k && k.kyc_status === "SUBMITTED";

  const d = dash.data;
  const due = d?.rent_summary.outstanding_dues ?? 0;
  const days = daysUntil(d?.rent_summary.rent_due_date);
  const today = menu.data?.menu_by_day?.[todayKey()] ?? [];
  const slot = scheduledMealSlot(clock);
  const activeMeal = today.find((m) => (m.meal_type ?? "").toUpperCase() === slot.mealType) ?? null;
  const hasDishes = !!activeMeal && activeMeal.dishes.length > 0;
  const name = d?.resident_info.full_name ?? "";
  const avatarUri = useProtectedImage(d?.resident_info.avatar_url ?? "/resident/selfie");

  const quick = [
    { label: t("home.qPay"), hint: t("home.qPayHint"), icon: Wallet, tone: "green" as Tint, href: "/resident/pay" },
    { label: t("home.qPass"), hint: t("home.qPassHint"), icon: QrCode, tone: "blue" as Tint, href: "/meal-pass" },
    { label: t("home.qIssue"), hint: t("home.qIssueHint"), icon: Wrench, tone: "amber" as Tint, href: "/new-complaint" },
    { label: t("home.qCall"), hint: t("home.qCallHint"), icon: Phone, tone: "sand" as Tint, href: "/call-management" },
  ];
  const quickRow = (
    <View style={{ flexDirection: "row", gap: space(wide ? 3 : 2), marginTop: space(3) }}>
      {quick.map((q) => (
        <Card key={q.href} onPress={() => router.push(q.href as never)} style={{ flex: 1, padding: wide ? space(4) : space(3), alignItems: wide ? "flex-start" : "center", gap: space(2) }}>
          <IconTile icon={q.icon} tone={q.tone} size={wide ? 42 : 38} />
          <Text style={[type.label, { color: color.ink, fontSize: wide ? 15 : 12, textAlign: wide ? "left" : "center" }]} numberOfLines={wide ? 1 : 2}>{q.label}</Text>
          {wide ? <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{q.hint}</Text> : null}
        </Card>
      ))}
    </View>
  );

  return (
    <Screen onRefresh={reload} refreshing={dash.refreshing}>
      {/* Header */}
      <Reveal>
        <View style={{ marginTop: space(3), marginBottom: space(3), flexDirection: "row", alignItems: "center", justifyContent: "space-between", display: wide ? "none" : "flex" }}>
          <Brand suffix="PGs" size={22} />
          <Pressable
            onPress={() => { tap(); router.push("/notifications"); }}
            hitSlop={10}
            accessibilityLabel={t("home.notifications")}
            style={{ width: 42, height: 42, borderRadius: radius.md, backgroundColor: color.card, borderWidth: 1, borderColor: color.line, alignItems: "center", justifyContent: "center" }}
          >
            <Bell size={20} color={color.ink} weight="regular" />
            {due > 0 || kycTodo ? (
              <View style={{ position: "absolute", top: 9, right: 10, width: 8, height: 8, borderRadius: 4, backgroundColor: color.bad }} />
            ) : null}
          </Pressable>
        </View>

        <View style={{ marginBottom: space(4), flexDirection: "row", alignItems: "center", gap: space(3.5) }}>
          <Springy onPress={() => { tap(); router.push("/resident/me"); }} accessibilityLabel={t("home.personal")} scaleTo={0.92}>
            <View style={{ padding: 2, borderRadius: 99, borderWidth: 2, borderColor: color.accent }}>
              <Avatar name={name || "?"} photoUrl={avatarUri} size={50} />
            </View>
          </Springy>
          <View style={{ flex: 1 }}>
            <Body muted style={{ fontSize: 13 }}>{greeting()}</Body>
            <Text style={[type.h1, { color: color.ink }]} numberOfLines={1}>{name ? name.split(" ")[0] : t("home.welcome")}</Text>
          </View>
          {wide ? (
            <Pressable {...fx("hover")} onPress={() => router.push("/notifications")} accessibilityLabel={t("home.notifications")}
              style={{ width: 44, height: 44, borderRadius: radius.md, backgroundColor: color.card, borderWidth: 1, borderColor: color.line, alignItems: "center", justifyContent: "center" }}>
              <Bell size={20} color={color.ink} />
              {due > 0 || kycTodo ? <View style={{ position: "absolute", top: 10, right: 11, width: 8, height: 8, borderRadius: 4, backgroundColor: color.bad }} /> : null}
            </Pressable>
          ) : null}
        </View>
      </Reveal>

      {wide ? (
        <>
        {quickRow}
        <View style={{ flexDirection: "row", gap: space(5), alignItems: "flex-start", marginTop: space(3) }}>
          <View style={{ flex: 1.2, minWidth: 0 }}>
      {kycTodo ? (
        <Reveal>
          <Card onPress={() => router.push("/complete-kyc")} style={{ flexDirection: "row", alignItems: "center", gap: space(3.5), marginBottom: space(3), borderColor: color.warn, backgroundColor: color.warnBg }}>
            <IconTile icon={IdentificationCard} tone="amber" />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>
                {k?.kyc_status === "REJECTED" ? t("home.kycResubmit") : t("home.kycComplete")}
              </Text>
              <Body muted style={{ fontSize: 13 }}>
                {k?.kyc_status === "REJECTED" && k.kyc_notes ? k.kyc_notes : k?.days_left != null ? (k.days_left === 1 ? t("home.kycDayLeft") : t("home.kycDaysLeft", { n: k.days_left })) : t("home.kycUpload")}
              </Body>
            </View>
          </Card>
        </Reveal>
      ) : kycWaiting ? (
        <Card tone="cream" style={{ marginBottom: space(3), flexDirection: "row", alignItems: "center", gap: space(3) }}>
          <IconTile icon={ClockCountdown} tone="blue" size={38} />
          <Body style={{ flex: 1, fontSize: 14 }}>{t("home.kycReview")}</Body>
        </Card>
      ) : null}

      {dash.loading ? <LoadingCards /> : dash.error ? <ErrorBox message={dash.error} onRetry={dash.reload} /> : d && (
        <>
          {/* Hero Stay / Rent Card */}
          <Reveal index={1}>
            {!d.stay_details.room_number && due <= 0 ? (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(2) }}>
                <Text style={[type.small, { color: "#9fd9b8", fontWeight: "700" }]}>{t("home.welcomeCaps")}</Text>
                <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: onBrandBlack }}>{t("home.bedTitle")}</Text>
                <Text style={[type.body, { color: "#d5e8dd" }]}>{t("home.bedSub")}</Text>
              </View>
            ) : d.stay_details.room_number && due <= 0 ? (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(4) }}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(2) }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#9fd9b8", fontWeight: "700" }]}>{t("home.caughtUp")}</Text>
                    <Text style={[type.h2, { color: onBrandBlack, marginTop: 2 }]} numberOfLines={1}>{d.stay_details.property_name}</Text>
                  </View>
                  <View style={{ backgroundColor: "#23684a", borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 5 }}>
                    <Text style={[type.small, { color: "#e6f5ec", fontWeight: "700" }]}>{t("home.rentPaid")}</Text>
                  </View>
                </View>
                <View style={{ flexDirection: "row", borderTopWidth: 1, borderTopColor: "#ffffff24", paddingTop: space(3.5), gap: space(2) }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.roomBed")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 16 }]}>{d.stay_details.room_number} · {d.stay_details.bed_number ?? "-"}</Text>
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.floor")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 16 }]}>{d.stay_details.floor_number != null ? String(d.stay_details.floor_number) : "-"}</Text>
                  </View>
                  <View style={{ flex: 1.2 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.joined")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 15 }]}>{fmtDateDMY(d.stay_details.living_since)}</Text>
                  </View>
                </View>
              </View>
            ) : (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(3) }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <Text style={[type.small, { color: "#c2e0d0", fontWeight: "600" }]}>{t("home.rentDue")}</Text>
                  {days !== null ? (
                    <View style={{ backgroundColor: days < 0 ? "#b3261e" : "#ffffff22", borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4 }}>
                      <Text style={[type.small, { color: "#ffffff", fontWeight: "700" }]}>{dueText(days)}</Text>
                    </View>
                  ) : null}
                </View>
                <CountUp value={due} format={rupees} style={{ fontSize: 44, fontWeight: "700", letterSpacing: -1.5, color: onBrandBlack }} />
                {d.rent_summary.rent_due_date ? (
                  <Text style={[type.small, { color: "#c2e0d0" }]}>{t("home.dueOn", { date: fmtDate(d.rent_summary.rent_due_date) })}</Text>
                ) : null}
                <Button title={t("home.payNow")} variant="secondary" icon={<Wallet size={18} color={color.ink} weight="bold" />} onPress={() => router.push("/resident/pay")} />
              </View>
            )}
          </Reveal>

          {/* Compact Property Pill when due > 0 */}
          {!d.stay_details.room_number || due > 0 ? (
            <Reveal index={2}>
              <Card style={{ marginTop: space(3), flexDirection: "row", alignItems: "center", gap: space(3.5) }}>
                <IconTile icon={Bed} tone="green" />
                <View style={{ flex: 1 }}>
                  <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{d.stay_details.property_name}</Text>
                  <Body muted style={{ fontSize: 13 }}>
                    {d.stay_details.room_number ? t("home.roomLine", { room: d.stay_details.room_number, bed: d.stay_details.bed_number ?? "-" }) : t("home.noRoom")}
                  </Body>
                </View>
              </Card>
            </Reveal>
          ) : null}
        </>
      )}

          </View>
          <View style={{ flex: 1, minWidth: 0, marginTop: -space(6) }}>
      <H2>{t("home.foodToday")}</H2>
      {menu.error && !menu.isEmptyError ? (
        <ErrorBox message={menu.error} onRetry={menu.reload} />
      ) : menu.loading ? (
        <LoadingCards n={1} />
      ) : (
        <Reveal index={4}>
          <Card onPress={() => router.push("/resident/food")} style={{ gap: space(3) }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
              <IconTile icon={(MEAL_ICON[slot.mealType] ?? [BowlFood])[0]} tone={(MEAL_ICON[slot.mealType] ?? [BowlFood, "sand"])[1]} />
              <View style={{ flex: 1 }}>
                <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                  <Text style={[type.h2, { color: color.ink }]}>{t(`meal.${slot.mealType}`)}</Text>
                  <Badge label={slot.isCurrent ? t("common.servingNow") : t("common.upNext")} tone={slot.isCurrent ? "ok" : "neutral"} />
                </View>
                <Body muted style={{ fontSize: 13 }}>
                  {activeMeal?.start_time ? (activeMeal.end_time ? t("common.timeRange", { from: activeMeal.start_time, to: activeMeal.end_time }) : activeMeal.start_time) : slot.window}
                </Body>
              </View>
            </View>
            {hasDishes ? (
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
                {activeMeal!.dishes.map((x) => (
                  <View key={x} style={{ backgroundColor: color.accentSoft, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 5 }}>
                    <Text style={[type.small, { color: color.accent, fontWeight: "600" }]}>{x}</Text>
                  </View>
                ))}
              </View>
            ) : (
              <Body muted style={{ fontSize: 14 }}>
                {t("home.noMenu", { meal: t(`meal.${slot.mealType}`).toLowerCase() })}
              </Body>
            )}
          </Card>
        </Reveal>
      )}

      <H2>{t("home.fromOwner")}</H2>
      {news.data?.length ? (
        <View style={{ gap: space(2.5) }}>
          {news.data.slice(0, 3).map((a, i) => (
            <Reveal key={a.id} index={5 + i}>
              <Card style={{ flexDirection: "row", gap: space(3) }}>
                <IconTile icon={Megaphone} tone="green" size={38} />
                <View style={{ flex: 1, gap: space(1) }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                    <Text style={[type.label, { color: color.ink, flex: 1 }]} numberOfLines={1}>{a.title}</Text>
                    <Text style={[type.small, { color: color.ink3 }]}>{fmtDate(a.created_at)}</Text>
                  </View>
                  <Body style={{ fontSize: 14 }}>{a.content}</Body>
                </View>
              </Card>
            </Reveal>
          ))}
        </View>
      ) : news.error && !news.isEmptyError ? <ErrorBox message={news.error} onRetry={news.reload} /> : news.loading ? <LoadingCards n={1} /> : <Card tone="cream"><Body muted>{t("home.noNews")}</Body></Card>}
          </View>
        </View>
        </>
      ) : (
        <>
      {kycTodo ? (
        <Reveal>
          <Card onPress={() => router.push("/complete-kyc")} style={{ flexDirection: "row", alignItems: "center", gap: space(3.5), marginBottom: space(3), borderColor: color.warn, backgroundColor: color.warnBg }}>
            <IconTile icon={IdentificationCard} tone="amber" />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>
                {k?.kyc_status === "REJECTED" ? t("home.kycResubmit") : t("home.kycComplete")}
              </Text>
              <Body muted style={{ fontSize: 13 }}>
                {k?.kyc_status === "REJECTED" && k.kyc_notes ? k.kyc_notes : k?.days_left != null ? (k.days_left === 1 ? t("home.kycDayLeft") : t("home.kycDaysLeft", { n: k.days_left })) : t("home.kycUpload")}
              </Body>
            </View>
          </Card>
        </Reveal>
      ) : kycWaiting ? (
        <Card tone="cream" style={{ marginBottom: space(3), flexDirection: "row", alignItems: "center", gap: space(3) }}>
          <IconTile icon={ClockCountdown} tone="blue" size={38} />
          <Body style={{ flex: 1, fontSize: 14 }}>{t("home.kycReview")}</Body>
        </Card>
      ) : null}

      {dash.loading ? <LoadingCards /> : dash.error ? <ErrorBox message={dash.error} onRetry={dash.reload} /> : d && (
        <>
          {/* Hero Stay / Rent Card */}
          <Reveal index={1}>
            {!d.stay_details.room_number && due <= 0 ? (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(2) }}>
                <Text style={[type.small, { color: "#9fd9b8", fontWeight: "700" }]}>{t("home.welcomeCaps")}</Text>
                <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.8, color: onBrandBlack }}>{t("home.bedTitle")}</Text>
                <Text style={[type.body, { color: "#d5e8dd" }]}>{t("home.bedSub")}</Text>
              </View>
            ) : d.stay_details.room_number && due <= 0 ? (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(4) }}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(2) }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#9fd9b8", fontWeight: "700" }]}>{t("home.caughtUp")}</Text>
                    <Text style={[type.h2, { color: onBrandBlack, marginTop: 2 }]} numberOfLines={1}>{d.stay_details.property_name}</Text>
                  </View>
                  <View style={{ backgroundColor: "#23684a", borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 5 }}>
                    <Text style={[type.small, { color: "#e6f5ec", fontWeight: "700" }]}>{t("home.rentPaid")}</Text>
                  </View>
                </View>
                <View style={{ flexDirection: "row", borderTopWidth: 1, borderTopColor: "#ffffff24", paddingTop: space(3.5), gap: space(2) }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.roomBed")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 16 }]}>{d.stay_details.room_number} · {d.stay_details.bed_number ?? "-"}</Text>
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.floor")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 16 }]}>{d.stay_details.floor_number != null ? String(d.stay_details.floor_number) : "-"}</Text>
                  </View>
                  <View style={{ flex: 1.2 }}>
                    <Text style={[type.small, { color: "#b7d9c6" }]}>{t("home.joined")}</Text>
                    <Text style={[type.label, { color: onBrandBlack, fontSize: 15 }]}>{fmtDateDMY(d.stay_details.living_since)}</Text>
                  </View>
                </View>
              </View>
            ) : (
              <View style={{ backgroundColor: "#143d2c", borderRadius: radius.lg, padding: space(5), gap: space(3) }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <Text style={[type.small, { color: "#c2e0d0", fontWeight: "600" }]}>{t("home.rentDue")}</Text>
                  {days !== null ? (
                    <View style={{ backgroundColor: days < 0 ? "#b3261e" : "#ffffff22", borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4 }}>
                      <Text style={[type.small, { color: "#ffffff", fontWeight: "700" }]}>{dueText(days)}</Text>
                    </View>
                  ) : null}
                </View>
                <CountUp value={due} format={rupees} style={{ fontSize: 44, fontWeight: "700", letterSpacing: -1.5, color: onBrandBlack }} />
                {d.rent_summary.rent_due_date ? (
                  <Text style={[type.small, { color: "#c2e0d0" }]}>{t("home.dueOn", { date: fmtDate(d.rent_summary.rent_due_date) })}</Text>
                ) : null}
                <Button title={t("home.payNow")} variant="secondary" icon={<Wallet size={18} color={color.ink} weight="bold" />} onPress={() => router.push("/resident/pay")} />
              </View>
            )}
          </Reveal>

          {/* Compact Property Pill when due > 0 */}
          {!d.stay_details.room_number || due > 0 ? (
            <Reveal index={2}>
              <Card style={{ marginTop: space(3), flexDirection: "row", alignItems: "center", gap: space(3.5) }}>
                <IconTile icon={Bed} tone="green" />
                <View style={{ flex: 1 }}>
                  <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{d.stay_details.property_name}</Text>
                  <Body muted style={{ fontSize: 13 }}>
                    {d.stay_details.room_number ? t("home.roomLine", { room: d.stay_details.room_number, bed: d.stay_details.bed_number ?? "-" }) : t("home.noRoom")}
                  </Body>
                </View>
              </Card>
            </Reveal>
          ) : null}
        </>
      )}

          {quickRow}
      <H2>{t("home.foodToday")}</H2>
      {menu.error && !menu.isEmptyError ? (
        <ErrorBox message={menu.error} onRetry={menu.reload} />
      ) : menu.loading ? (
        <LoadingCards n={1} />
      ) : (
        <Reveal index={4}>
          <Card onPress={() => router.push("/resident/food")} style={{ gap: space(3) }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
              <IconTile icon={(MEAL_ICON[slot.mealType] ?? [BowlFood])[0]} tone={(MEAL_ICON[slot.mealType] ?? [BowlFood, "sand"])[1]} />
              <View style={{ flex: 1 }}>
                <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                  <Text style={[type.h2, { color: color.ink }]}>{t(`meal.${slot.mealType}`)}</Text>
                  <Badge label={slot.isCurrent ? t("common.servingNow") : t("common.upNext")} tone={slot.isCurrent ? "ok" : "neutral"} />
                </View>
                <Body muted style={{ fontSize: 13 }}>
                  {activeMeal?.start_time ? (activeMeal.end_time ? t("common.timeRange", { from: activeMeal.start_time, to: activeMeal.end_time }) : activeMeal.start_time) : slot.window}
                </Body>
              </View>
            </View>
            {hasDishes ? (
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
                {activeMeal!.dishes.map((x) => (
                  <View key={x} style={{ backgroundColor: color.accentSoft, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 5 }}>
                    <Text style={[type.small, { color: color.accent, fontWeight: "600" }]}>{x}</Text>
                  </View>
                ))}
              </View>
            ) : (
              <Body muted style={{ fontSize: 14 }}>
                {t("home.noMenu", { meal: t(`meal.${slot.mealType}`).toLowerCase() })}
              </Body>
            )}
          </Card>
        </Reveal>
      )}

      <H2>{t("home.fromOwner")}</H2>
      {news.data?.length ? (
        <View style={{ gap: space(2.5) }}>
          {news.data.slice(0, 3).map((a, i) => (
            <Reveal key={a.id} index={5 + i}>
              <Card style={{ flexDirection: "row", gap: space(3) }}>
                <IconTile icon={Megaphone} tone="green" size={38} />
                <View style={{ flex: 1, gap: space(1) }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
                    <Text style={[type.label, { color: color.ink, flex: 1 }]} numberOfLines={1}>{a.title}</Text>
                    <Text style={[type.small, { color: color.ink3 }]}>{fmtDate(a.created_at)}</Text>
                  </View>
                  <Body style={{ fontSize: 14 }}>{a.content}</Body>
                </View>
              </Card>
            </Reveal>
          ))}
        </View>
      ) : news.error && !news.isEmptyError ? <ErrorBox message={news.error} onRetry={news.reload} /> : news.loading ? <LoadingCards n={1} /> : <Card tone="cream"><Body muted>{t("home.noNews")}</Body></Card>}
        </>
      )}
    </Screen>
  );
}
