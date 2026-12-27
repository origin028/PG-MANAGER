import { useState } from "react";
import { Text, View } from "react-native";
import { Camera, CheckCircle } from "phosphor-react-native";
import { MealPhoto } from "@/components/meal-photo";
import { TimePickerField } from "@/components/time-picker-field";
import { Body, Button, Card, ErrorBox, Field, LoadingCards, Segmented } from "@/components/ui";
import { api } from "@/lib/api";
import { todayKey } from "@/lib/dates";
import { appendFile, pickImage, SNAPSHOT } from "@/lib/upload";
import { color, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Item = { id: string; day_of_week: string; meal_type: string; dishes: string[]; start_time?: string; end_time?: string; has_image?: boolean };
const DAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"];
const MEALS = ["BREAKFAST", "LUNCH", "DINNER"];
/** The usual hours, the same as the server's meal_times.DEFAULT_WINDOWS: used when a time is left empty. */
const DEFAULT_TIMES: Record<string, [string, string]> = {
  BREAKFAST: ["07:00 AM", "10:00 AM"],
  LUNCH: ["12:00 PM", "03:00 PM"],
  DINNER: ["07:30 PM", "10:30 PM"],
};
const nice = (m: string) => m.charAt(0) + m.slice(1).toLowerCase();

function MealEditor({ propertyId, day, meal, item, onSaved }: { propertyId: string; day: string; meal: string; item?: Item; onSaved: () => void }) {
  const [dishes, setDishes] = useState((item?.dishes ?? []).join("\n"));
  const [start, setStart] = useState(item?.start_time ?? "");
  const [end, setEnd] = useState(item?.end_time ?? "");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [photoV, setPhotoV] = useState(0);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setBusy(true); setError(null); setSaved(false);
    const body = { dishes: dishes.split("\n").map((d) => d.trim()).filter(Boolean), start_time: start.trim() || null, end_time: end.trim() || null };
    try {
      if (item) await api(`/food-menus/${item.id}`, { method: "PATCH", json: body });
      else await api("/food-menus", { method: "POST", json: { ...body, property_id: propertyId, day_of_week: day, meal_type: meal } });
      setSaved(true); onSaved();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function photo() {
    if (!item) return;
    setError(null);
    try {
      const p = await pickImage("library", false, SNAPSHOT);
      if (!p) return;
      setBusy(true);
      const form = new FormData();
      await appendFile(form, "photo", p);
      await api(`/food-menus/${item.id}/image`, { method: "POST", body: form });
      setPhotoV((v) => v + 1); onSaved();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Card style={{ gap: space(1) }}>
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginBottom: space(3) }}>
        <Text style={[type.h2, { color: color.ink }]}>{nice(meal)}</Text>
        {saved ? <CheckCircle size={22} color={color.ok} weight="fill" /> : null}
      </View>
      {item?.has_image || photoV ? <View style={{ marginBottom: space(3) }}><MealPhoto menuId={item!.id} version={photoV} /></View> : null}
      <Field label="Dishes (one per line)" value={dishes} onChangeText={(t) => { setDishes(t); setSaved(false); }} multiline placeholder={"Rice\nDal\nRoti"} />
      <View style={{ flexDirection: "row", gap: space(3) }}>
        <View style={{ flex: 1 }}>
          <TimePickerField
            label="From"
            value={start}
            defaultTime={DEFAULT_TIMES[meal]?.[0] ?? "07:00 AM"}
            placeholder={`Usual ${DEFAULT_TIMES[meal]?.[0] ?? ""}`}
            onChange={(v) => { setStart(v); setSaved(false); }}
          />
        </View>
        <View style={{ flex: 1 }}>
          <TimePickerField
            label="To"
            value={end}
            defaultTime={DEFAULT_TIMES[meal]?.[1] ?? "10:00 AM"}
            placeholder={`Usual ${DEFAULT_TIMES[meal]?.[1] ?? ""}`}
            onChange={(v) => { setEnd(v); setSaved(false); }}
          />
        </View>
      </View>
      {error ? <ErrorBox message={error} /> : null}
      <View style={{ flexDirection: "row", gap: space(2) }}>
        <Button title={item ? "Save" : "Add to menu"} variant="secondary" onPress={save} loading={busy} disabled={!dishes.trim()} style={{ flex: 1 }} />
        {item ? <Button title="Photo" variant="secondary" icon={<Camera size={18} color={color.ink} />} onPress={photo} style={{ flex: 1 }} /> : null}
      </View>
    </Card>
  );
}

/** Weekly menu editor used by both the owner and the kitchen. Timings also define when meal passes scan. */
export function MenuEditor({ propertyId }: { propertyId: string }) {
  const [day, setDay] = useState<string>(todayKey());
  const { data, error, isEmptyError, loading, reload } = useData<Item[]>(`/food-menus?property_id=${propertyId}`);
  const items = (Array.isArray(data) ? data : []).filter((i) => i.day_of_week === day);
  return (
    <>
      <Segmented value={day} onChange={setDay} options={DAYS.map((d) => ({ value: d, label: d === todayKey() ? "Today" : nice(d).slice(0, 3) }))} />
      <View style={{ height: space(4) }} />
      {loading ? <LoadingCards /> : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : (
        <View style={{ gap: space(3), maxWidth: 640 }}>
          {MEALS.map((m) => {
            const it = items.find((i) => i.meal_type === m);
            return <MealEditor key={`${day}-${m}-${it?.id ?? "new"}-${(it?.dishes ?? []).join("|")}-${it?.start_time ?? ""}-${it?.end_time ?? ""}-${it?.has_image ? 1 : 0}`} propertyId={propertyId} day={day} meal={m} item={it} onSaved={reload} />;
          })}
          <Body muted>Photos are optional. Residents see them on their Food tab.</Body>
        </View>
      )}
    </>
  );
}
