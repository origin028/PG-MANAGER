/**
 * Alarm-style scrollable wheel time picker (Android, iOS, web) with no extra native dependencies.
 * Parses common formats ("07:30 AM", "7.30pm", "13:30") and emits "HH:MM AM/PM" matching backend meal_times.py.
 */
import { useRef, useState, type ComponentRef } from "react";
import {
  Modal,
  Pressable,
  ScrollView,
  Text,
  View,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from "react-native";
import { Clock, X } from "phosphor-react-native";
import { Button, tap } from "@/components/ui";
import { useRoomy } from "@/lib/layout";
import { color, radius, shadow, space, type } from "@/lib/theme";

const ITEM_H = 44;
const VISIBLE_ROWS = 5;
const WHEEL_H = ITEM_H * VISIBLE_ROWS;
const PAD = ITEM_H * 2;

const HOURS = Array.from({ length: 12 }, (_, i) => i + 1); // 1..12
const MINUTES = Array.from({ length: 60 }, (_, i) => i); // 0..59
const PERIODS: ("AM" | "PM")[] = ["AM", "PM"];

const pad2 = (n: number) => String(n).padStart(2, "0");

export function parseTimeParts(raw?: string | null): { hour12: number; minute: number; period: "AM" | "PM" } | null {
  const m = (raw ?? "").trim().toUpperCase().match(/^(\d{1,2})(?:[:.](\d{2}))?(?::\d{2})?\s*([AP])?(?:\.?M\.?)?$/);
  if (!m || !(m[2] || m[3])) return null;
  let h = Number(m[1]);
  const min = Number(m[2] ?? "0");
  if (Number.isNaN(h) || Number.isNaN(min) || min < 0 || min > 59) return null;
  if (m[3]) {
    if (h < 1 || h > 12) return null;
    return { hour12: h, minute: min, period: m[3] === "P" ? "PM" : "AM" };
  }
  if (h < 0 || h > 23) return null;
  const period: "AM" | "PM" = h >= 12 ? "PM" : "AM";
  h = h % 12 || 12;
  return { hour12: h, minute: min, period };
}

export function formatTime12(hour12: number, minute: number, period: "AM" | "PM"): string {
  return `${pad2(hour12)}:${pad2(minute)} ${period}`;
}

function WheelColumn<T extends string | number>({
  items,
  selectedIndex,
  onSelectIndex,
  formatItem,
  scrollRef,
  accessibilityLabel,
}: {
  items: readonly T[];
  selectedIndex: number;
  onSelectIndex: (idx: number) => void;
  formatItem: (v: T) => string;
  scrollRef: React.RefObject<ComponentRef<typeof ScrollView> | null>;
  accessibilityLabel: string;
}) {
  const clamp = (idx: number) => Math.max(0, Math.min(items.length - 1, idx));

  const onScrollStop = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    const y = e.nativeEvent.contentOffset.y;
    const idx = clamp(Math.round(y / ITEM_H));
    if (idx !== selectedIndex) {
      tap();
      onSelectIndex(idx);
    }
  };

  return (
    <View style={{ flex: 1, height: WHEEL_H, overflow: "hidden" }}>
      <ScrollView
        ref={scrollRef}
        showsVerticalScrollIndicator={false}
        snapToInterval={ITEM_H}
        decelerationRate="fast"
        nestedScrollEnabled
        accessibilityLabel={accessibilityLabel}
        contentContainerStyle={{ paddingVertical: PAD }}
        onMomentumScrollEnd={onScrollStop}
        onScrollEndDrag={onScrollStop}
      >
        {items.map((item, idx) => {
          const active = idx === selectedIndex;
          return (
            <Pressable
              key={String(item)}
              onPress={() => {
                tap();
                onSelectIndex(idx);
                scrollRef.current?.scrollTo({ y: idx * ITEM_H, animated: true });
              }}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              style={{ height: ITEM_H, alignItems: "center", justifyContent: "center" }}
            >
              <Text
                style={{
                  fontSize: active ? 22 : 17,
                  fontWeight: active ? "700" : "500",
                  color: active ? color.accent : color.ink3,
                  opacity: Math.abs(idx - selectedIndex) > 1 ? 0.45 : 1,
                  fontVariant: ["tabular-nums"],
                }}
              >
                {formatItem(item)}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>
    </View>
  );
}

export function TimePickerField({
  label,
  value,
  onChange,
  placeholder = "07:30 AM",
  defaultTime = "07:30 AM",
  allowClear = true,
  hint,
  error,
}: {
  label: string;
  value?: string | null;
  onChange: (formatted: string) => void;
  placeholder?: string;
  defaultTime?: string;
  allowClear?: boolean;
  hint?: string;
  error?: string | null;
}) {
  const roomy = useRoomy();
  const [open, setOpen] = useState(false);
  const [hourIdx, setHourIdx] = useState(6); // 07
  const [minIdx, setMinIdx] = useState(30); // 30
  const [periodIdx, setPeriodIdx] = useState(0); // AM

  const hourRef = useRef<ComponentRef<typeof ScrollView> | null>(null);
  const minRef = useRef<ComponentRef<typeof ScrollView> | null>(null);
  const periodRef = useRef<ComponentRef<typeof ScrollView> | null>(null);

  const openPicker = () => {
    const parts = parseTimeParts(value) ?? parseTimeParts(defaultTime) ?? { hour12: 7, minute: 30, period: "AM" as const };
    const hI = parts.hour12 - 1;
    const mI = parts.minute;
    const pI = parts.period === "PM" ? 1 : 0;
    setHourIdx(hI);
    setMinIdx(mI);
    setPeriodIdx(pI);
    setOpen(true);
    setTimeout(() => {
      hourRef.current?.scrollTo({ y: hI * ITEM_H, animated: false });
      minRef.current?.scrollTo({ y: mI * ITEM_H, animated: false });
      periodRef.current?.scrollTo({ y: pI * ITEM_H, animated: false });
    }, 60);
  };

  const parsed = parseTimeParts(value);
  const display = parsed ? formatTime12(parsed.hour12, parsed.minute, parsed.period) : (value ?? "").trim();

  const confirm = () => {
    onChange(formatTime12(HOURS[hourIdx], MINUTES[minIdx], PERIODS[periodIdx]));
    setOpen(false);
  };

  return (
    <View style={{ marginBottom: space(4), maxWidth: roomy ? 520 : undefined }}>
      <Text style={[type.label, { color: color.ink, marginBottom: space(1.5) }]}>{label}</Text>
      <Pressable
        onPress={openPicker}
        accessibilityRole="button"
        accessibilityLabel={`${label}, ${display || "select time"}`}
        style={({ pressed }) => ({
          height: 46,
          borderRadius: radius.md,
          borderWidth: 1,
          borderColor: error ? color.bad : color.line,
          backgroundColor: color.card,
          paddingHorizontal: space(3.5),
          flexDirection: "row",
          alignItems: "center",
          justifyContent: "space-between",
          opacity: pressed ? 0.85 : 1,
        })}
      >
        <Text style={[type.body, { color: display ? color.ink : color.ink3, fontVariant: ["tabular-nums"] }]}>
          {display || placeholder}
        </Text>
        <Clock size={20} color={color.accent} />
      </Pressable>
      {error ? (
        <Text style={[type.small, { color: color.bad, marginTop: space(1.5) }]}>{error}</Text>
      ) : hint ? (
        <Text style={[type.small, { color: color.ink3, marginTop: space(1.5) }]}>{hint}</Text>
      ) : null}

      <Modal
        transparent
        visible={open}
        animationType="fade"
        onRequestClose={() => setOpen(false)}
        statusBarTranslucent
        onShow={() => {
          hourRef.current?.scrollTo({ y: hourIdx * ITEM_H, animated: false });
          minRef.current?.scrollTo({ y: minIdx * ITEM_H, animated: false });
          periodRef.current?.scrollTo({ y: periodIdx * ITEM_H, animated: false });
        }}
      >
        <Pressable onPress={() => setOpen(false)} style={{ flex: 1, backgroundColor: "#0a120d80", alignItems: "center", justifyContent: "center", padding: space(4) }}>
          <Pressable
            onPress={(e) => e.stopPropagation()}
            style={[{ width: "100%", maxWidth: 340, backgroundColor: color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: color.line, padding: space(4), gap: space(3) }, shadow]}
          >
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={[type.h2, { color: color.ink }]}>{label} time</Text>
              <Pressable onPress={() => setOpen(false)} hitSlop={10} accessibilityLabel="Close time picker" style={{ width: 32, height: 32, borderRadius: radius.sm, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
                <X size={16} color={color.ink} weight="bold" />
              </Pressable>
            </View>

            <View style={{ alignItems: "center", paddingVertical: space(1) }}>
              <Text style={{ fontSize: 28, fontWeight: "700", letterSpacing: -0.6, color: color.ink, fontVariant: ["tabular-nums"] }}>
                {formatTime12(HOURS[hourIdx], MINUTES[minIdx], PERIODS[periodIdx])}
              </Text>
            </View>

            <View style={{ position: "relative", height: WHEEL_H, flexDirection: "row", alignItems: "center", borderRadius: radius.md, backgroundColor: color.cream, overflow: "hidden" }}>
              {/* Centered alarm-style selection band */}
              <View
                pointerEvents="none"
                style={{
                  position: "absolute",
                  left: space(2),
                  right: space(2),
                  top: PAD,
                  height: ITEM_H,
                  borderRadius: radius.sm,
                  backgroundColor: color.card,
                  borderWidth: 1,
                  borderColor: color.accent,
                }}
              />
              <WheelColumn items={HOURS} selectedIndex={hourIdx} onSelectIndex={setHourIdx} formatItem={pad2} scrollRef={hourRef} accessibilityLabel="Hour" />
              <Text style={{ fontSize: 22, fontWeight: "700", color: color.ink, zIndex: 1 }}>:</Text>
              <WheelColumn items={MINUTES} selectedIndex={minIdx} onSelectIndex={setMinIdx} formatItem={pad2} scrollRef={minRef} accessibilityLabel="Minute" />
              <WheelColumn items={PERIODS} selectedIndex={periodIdx} onSelectIndex={setPeriodIdx} formatItem={(p) => p} scrollRef={periodRef} accessibilityLabel="AM or PM" />
            </View>

            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space(2), paddingTop: space(1) }}>
              {allowClear ? (
                <Pressable onPress={() => { onChange(""); setOpen(false); }} hitSlop={8} style={{ paddingHorizontal: space(2) }}>
                  <Text style={[type.label, { color: color.bad }]}>Clear</Text>
                </Pressable>
              ) : <View />}
              <View style={{ flexDirection: "row", gap: space(2) }}>
                <Button title="Cancel" variant="ghost" onPress={() => setOpen(false)} />
                <Button title="Done" onPress={confirm} />
              </View>
            </View>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}
