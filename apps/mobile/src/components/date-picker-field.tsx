/**
 * Cross-platform calendar date picker (Android, iOS, web) with no extra native dependencies.
 * Displays DD/MM/YYYY to the user and emits/accepts YYYY-MM-DD for the backend API.
 */
import { useState } from "react";
import { Modal, Pressable, Text, View } from "react-native";
import { CalendarBlank, CaretLeft, CaretRight, X } from "phosphor-react-native";
import { fmtDateDMY, localToday } from "@/lib/dates";
import { useRoomy } from "@/lib/layout";
import { color, radius, shadow, space, type } from "@/lib/theme";

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

const pad2 = (n: number) => String(n).padStart(2, "0");
const toIso = (y: number, m: number, d: number) => `${y}-${pad2(m + 1)}-${pad2(d)}`;

function parseIso(v?: string | null): { y: number; m: number; d: number } | null {
  const m = (v ?? "").slice(0, 10).match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const y = Number(m[1]), mo = Number(m[2]) - 1, d = Number(m[3]);
  const dt = new Date(Date.UTC(y, mo, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo || dt.getUTCDate() !== d) return null;
  return { y, m: mo, d };
}

export function DatePickerField({
  label,
  value,
  onChange,
  placeholder = "DD/MM/YYYY",
  minDate,
  maxDate,
  allowClear = false,
  compact = false,
  hint,
  error,
}: {
  label: string;
  value?: string | null;
  onChange: (isoDate: string) => void;
  placeholder?: string;
  minDate?: string;
  maxDate?: string;
  allowClear?: boolean;
  compact?: boolean;
  hint?: string;
  error?: string | null;
}) {
  const roomy = useRoomy();
  const [open, setOpen] = useState(false);
  const todayIso = localToday();
  const todayParts = parseIso(todayIso)!;
  const [viewYear, setViewYear] = useState(todayParts.y);
  const [viewMonth, setViewMonth] = useState(todayParts.m);

  const openPicker = () => {
    const base = parseIso(value) ?? parseIso(maxDate && maxDate < todayIso ? maxDate : todayIso) ?? todayParts;
    setViewYear(base.y);
    setViewMonth(base.m);
    setOpen(true);
  };

  const selectedIso = parseIso(value) ? String(value).slice(0, 10) : "";
  const firstDay = new Date(Date.UTC(viewYear, viewMonth, 1)).getUTCDay();
  const daysInMonth = new Date(Date.UTC(viewYear, viewMonth + 1, 0)).getUTCDate();
  const cells: (number | null)[] = [
    ...Array.from({ length: firstDay }, () => null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ];
  while (cells.length % 7 !== 0) cells.push(null);

  const shiftMonth = (delta: number) => {
    let m = viewMonth + delta;
    let y = viewYear;
    if (m < 0) { m = 11; y -= 1; }
    if (m > 11) { m = 0; y += 1; }
    setViewYear(y);
    setViewMonth(m);
  };

  const shiftYear = (delta: number) => setViewYear((y) => Math.max(1900, Math.min(2100, y + delta)));

  const isDisabled = (iso: string) => (!!minDate && iso < minDate) || (!!maxDate && iso > maxDate);

  const pickDay = (d: number) => {
    const iso = toIso(viewYear, viewMonth, d);
    if (isDisabled(iso)) return;
    onChange(iso);
    setOpen(false);
  };

  return (
    <View style={{ marginBottom: compact ? 0 : space(4), maxWidth: roomy && !compact ? 520 : undefined }}>
      {label ? <Text style={[type.label, { color: color.ink, marginBottom: space(1.5) }]}>{label}</Text> : null}
      <Pressable
        onPress={openPicker}
        accessibilityRole="button"
        accessibilityLabel={`${label || placeholder}, ${selectedIso ? fmtDateDMY(selectedIso) : "select date"}`}
        style={({ pressed }) => ({
          height: compact ? 42 : 46,
          borderRadius: radius.md,
          borderWidth: 1,
          borderColor: error ? color.bad : color.field,
          backgroundColor: color.card,
          paddingHorizontal: space(compact ? 3 : 3.5),
          flexDirection: "row",
          alignItems: "center",
          justifyContent: "space-between",
          opacity: pressed ? 0.85 : 1,
        })}
      >
        <Text style={[type.body, { fontSize: compact ? 13 : 15, color: selectedIso ? color.ink : color.ink3, fontVariant: ["tabular-nums"] }]} numberOfLines={1}>
          {selectedIso ? fmtDateDMY(selectedIso) : placeholder}
        </Text>
        <CalendarBlank size={compact ? 17 : 20} color={color.accent} />
      </Pressable>
      {error ? (
        <Text style={[type.small, { color: color.bad, marginTop: space(1.5) }]}>{error}</Text>
      ) : hint ? (
        <Text style={[type.small, { color: color.ink3, marginTop: space(1.5) }]}>{hint}</Text>
      ) : null}

      <Modal transparent visible={open} animationType="fade" onRequestClose={() => setOpen(false)} statusBarTranslucent>
        <Pressable onPress={() => setOpen(false)} style={{ flex: 1, backgroundColor: "#0a120d80", alignItems: "center", justifyContent: "center", padding: space(4) }}>
          <Pressable
            onPress={(e) => e.stopPropagation()}
            style={[{ width: "100%", maxWidth: 360, backgroundColor: color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: color.line, padding: space(4), gap: space(3) }, shadow]}
          >
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={[type.h2, { color: color.ink }]}>{label}</Text>
              <Pressable onPress={() => setOpen(false)} hitSlop={10} accessibilityLabel="Close calendar" style={{ width: 32, height: 32, borderRadius: radius.sm, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
                <X size={16} color={color.ink} weight="bold" />
              </Pressable>
            </View>

            {/* Year selector */}
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", backgroundColor: color.cream, borderRadius: radius.md, paddingHorizontal: space(2), height: 38 }}>
              <Pressable onPress={() => shiftYear(-1)} hitSlop={8} accessibilityLabel="Previous year" style={{ padding: space(1.5) }}>
                <CaretLeft size={16} color={color.ink} weight="bold" />
              </Pressable>
              <Text style={[type.label, { color: color.ink, fontVariant: ["tabular-nums"] }]}>{viewYear}</Text>
              <Pressable onPress={() => shiftYear(1)} hitSlop={8} accessibilityLabel="Next year" style={{ padding: space(1.5) }}>
                <CaretRight size={16} color={color.ink} weight="bold" />
              </Pressable>
            </View>

            {/* Month selector */}
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: space(1) }}>
              <Pressable onPress={() => shiftMonth(-1)} hitSlop={8} accessibilityLabel="Previous month" style={{ width: 34, height: 34, borderRadius: radius.sm, borderWidth: 1, borderColor: color.line, alignItems: "center", justifyContent: "center" }}>
                <CaretLeft size={16} color={color.ink} weight="bold" />
              </Pressable>
              <Text style={[type.label, { color: color.ink, fontSize: 15 }]}>{MONTHS[viewMonth]}</Text>
              <Pressable onPress={() => shiftMonth(1)} hitSlop={8} accessibilityLabel="Next month" style={{ width: 34, height: 34, borderRadius: radius.sm, borderWidth: 1, borderColor: color.line, alignItems: "center", justifyContent: "center" }}>
                <CaretRight size={16} color={color.ink} weight="bold" />
              </Pressable>
            </View>

            {/* Weekday headers */}
            <View style={{ flexDirection: "row" }}>
              {WEEKDAYS.map((w) => (
                <View key={w} style={{ flex: 1, alignItems: "center", paddingVertical: space(1) }}>
                  <Text style={[type.small, { color: color.ink3, fontWeight: "600" }]}>{w}</Text>
                </View>
              ))}
            </View>

            {/* Day grid */}
            <View style={{ gap: space(1) }}>
              {Array.from({ length: cells.length / 7 }, (_, row) => (
                <View key={row} style={{ flexDirection: "row" }}>
                  {cells.slice(row * 7, row * 7 + 7).map((d, col) => {
                    if (d == null) return <View key={col} style={{ flex: 1, height: 38 }} />;
                    const iso = toIso(viewYear, viewMonth, d);
                    const selected = iso === selectedIso;
                    const isToday = iso === todayIso;
                    const disabled = isDisabled(iso);
                    return (
                      <Pressable
                        key={col}
                        disabled={disabled}
                        onPress={() => pickDay(d)}
                        accessibilityRole="button"
                        accessibilityLabel={fmtDateDMY(iso)}
                        accessibilityState={{ selected, disabled }}
                        style={{
                          flex: 1,
                          height: 38,
                          alignItems: "center",
                          justifyContent: "center",
                          borderRadius: radius.sm,
                          backgroundColor: selected ? color.accent : isToday ? color.accentSoft : "transparent",
                          opacity: disabled ? 0.3 : 1,
                        }}
                      >
                        <Text style={[type.small, { fontSize: 13, fontWeight: selected || isToday ? "700" : "500", color: selected ? color.onAccent : isToday ? color.accent : color.ink, fontVariant: ["tabular-nums"] }]}>
                          {d}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              ))}
            </View>

            <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingTop: space(2), borderTopWidth: 1, borderTopColor: color.line }}>
              {allowClear ? (
                <Pressable onPress={() => { onChange(""); setOpen(false); }} hitSlop={8}>
                  <Text style={[type.label, { color: color.bad }]}>Clear</Text>
                </Pressable>
              ) : <View />}
              {!isDisabled(todayIso) ? (
                <Pressable onPress={() => { onChange(todayIso); setOpen(false); }} hitSlop={8}>
                  <Text style={[type.label, { color: color.accent }]}>Today</Text>
                </Pressable>
              ) : null}
            </View>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}
