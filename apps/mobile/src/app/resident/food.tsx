import { router } from "expo-router";
import { useState } from "react";
import { Text, View } from "react-native";
import { ForkKnife, QrCode } from "phosphor-react-native";
import { MealPhoto } from "@/components/meal-photo";
import { Reveal } from "@/components/motion";
import { Body, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, Title, Badge } from "@/components/ui";
import { todayKey } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { mealNow } from "@/lib/meals";
import { color, radius, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Meal = { id: string; meal_type: string; dishes: string[]; start_time?: string; end_time?: string; has_image?: boolean };
type Menu = { menu_by_day: Record<string, Meal[]> };
const ORDER = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"];
const MEAL_ORDER = ["BREAKFAST", "LUNCH", "SNACKS", "DINNER"];

export default function Food() {
  const { data, error, isEmptyError, loading, refreshing, reload } = useData<Menu>("/resident/food-menu");
  const { t, tOr } = useI18n();
  const [day, setDay] = useState<string>(todayKey());
  const pass = useData<{ enabled?: boolean }>("/resident/meal-pass");
  const meals = [...(data?.menu_by_day?.[day] ?? [])].sort((a, b) => MEAL_ORDER.indexOf(a.meal_type) - MEAL_ORDER.indexOf(b.meal_type));
  const live = day === todayKey() ? mealNow(meals) : { now: null, next: null };

  return (
    <Screen onRefresh={reload} refreshing={refreshing}>
      <Title sub={t("food.sub")}>{t("food.title")}</Title>
      {pass.data?.enabled ? <Button title={t("food.mealPass")} icon={<QrCode size={20} color={color.onAccent} />} onPress={() => router.push("/meal-pass")} style={{ marginBottom: space(5) }} /> : null}
      <Segmented value={day} onChange={setDay} options={ORDER.map((d) => ({ value: d, label: d === todayKey() ? t("food.today") : tOr(`day.${d}`, d.slice(0, 3).charAt(0) + d.slice(1, 3).toLowerCase()) }))} />
      <View style={{ height: space(4) }} />
      {loading ? <LoadingCards /> : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : meals.length ? (
        <View key={day} style={{ gap: space(3) }}>
          {meals.map((m, i) => (
            <Reveal key={m.meal_type} index={i}>
            <Card style={{ gap: space(2), ...(m === live.now ? { borderColor: color.accent } : {}) }}>
              {m === live.now || m === live.next ? (
                <View style={{ alignSelf: "flex-start" }}><Badge label={m === live.now ? t("common.servingNow") : t("common.upNext")} tone={m === live.now ? "ok" : "neutral"} /></View>
              ) : null}
              {m.has_image ? <MealPhoto menuId={m.id} height={180} /> : null}
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "baseline" }}>
                <Text style={[type.h2, { color: color.ink }]}>{tOr(`meal.${m.meal_type}`, m.meal_type.charAt(0) + m.meal_type.slice(1).toLowerCase())}</Text>
                {m.start_time ? <Body muted>{m.end_time ? t("common.timeRange", { from: m.start_time, to: m.end_time }) : m.start_time}</Body> : null}
              </View>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
                {m.dishes.map((d) => (
                  <View key={d} style={{ backgroundColor: color.cream, borderRadius: radius.sm, paddingHorizontal: 10, paddingVertical: 5 }}>
                    <Text style={[type.small, { color: color.ink, fontWeight: "600" }]}>{d}</Text>
                  </View>
                ))}
              </View>
            </Card>
            </Reveal>
          ))}
        </View>
      ) : <Empty icon={<ForkKnife size={44} color={color.ink} weight="light" />} title={t("food.emptyTitle")} body={t("food.emptyBody")} />}
    </Screen>
  );
}
