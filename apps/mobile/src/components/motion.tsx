/**
 * Motion + feedback kit: entrance animations, count-up numbers, springy press, icon tiles,
 * toasts, a bottom sheet and a floating action button. Built on React Native's Animated so it
 * works the same on iOS, Android and the web build, with no extra native dependencies.
 */
import * as Haptics from "expo-haptics";
import { useEffect, useState, useSyncExternalStore, type ComponentType, type ReactNode } from "react";
import { AccessibilityInfo, Animated, Easing, Modal, Platform, Pressable, ScrollView, StyleSheet, Text, View, type StyleProp, type ViewStyle } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { CheckCircle, WarningCircle, X } from "phosphor-react-native";
import { color, radius, shadow, space, tint, type, type Tint } from "@/lib/theme";
import { fx } from "@/lib/fx";
import { NarrowContext, useWide } from "@/lib/layout";

const ND = Platform.OS !== "web"; // native driver isn't available on web

/** Respect the system "reduce motion" setting. */
let reduceMotion = false;
AccessibilityInfo.isReduceMotionEnabled?.().then((v) => { reduceMotion = v; }).catch(() => {});

export const buzz = (kind: "success" | "warning" | "select" = "select") => {
  if (Platform.OS === "web") return;
  if (kind === "select") Haptics.selectionAsync().catch(() => {});
  else Haptics.notificationAsync(kind === "success" ? Haptics.NotificationFeedbackType.Success : Haptics.NotificationFeedbackType.Warning).catch(() => {});
};

/** Fades and slides its children in. Give each item in a list a growing `index` for a stagger. */
export function Reveal({ children, index = 0, style, from = 6 }: { children: ReactNode; index?: number; style?: StyleProp<ViewStyle>; from?: number }) {
  const [v] = useState(() => new Animated.Value(reduceMotion ? 1 : 0));
  useEffect(() => {
    if (reduceMotion) return;
    const a = Animated.timing(v, { toValue: 1, duration: 200, delay: Math.min(index, 5) * 25, easing: Easing.out(Easing.cubic), useNativeDriver: ND });
    a.start();
    return () => a.stop();
  }, [v, index]);
  return (
    <Animated.View style={[style, { opacity: v, transform: [{ translateY: v.interpolate({ inputRange: [0, 1], outputRange: [from, 0] }) }] }]}>
      {children}
    </Animated.View>
  );
}

/** A formatted headline number. Digits are tabular so columns of amounts line up. */
export function CountUp({ value, format = (n) => String(Math.round(n)), style }: { value: number; format?: (n: number) => string; style?: StyleProp<object> }) {
  return <Text style={[{ fontVariant: ["tabular-nums"] }, style] as never}>{format(value)}</Text>;
}

/** Pressable that springs down when touched and back when released. */
export function Springy({ children, onPress, onLongPress, style, scaleTo = 0.96, disabled, accessibilityLabel, accessibilityRole = "button", fx: effects }: {
  /** Web-only hover effects for the visible surface, see lib/fx.ts. */
  fx?: string;
  children: ReactNode; onPress?: () => void; onLongPress?: () => void; style?: StyleProp<ViewStyle>; scaleTo?: number; disabled?: boolean;
  accessibilityLabel?: string; accessibilityRole?: "button" | "link" | "tab";
}) {
  const [s] = useState(() => new Animated.Value(1));
  const to = (n: number) => Animated.spring(s, { toValue: n, useNativeDriver: ND, speed: 40, bounciness: 0 }).start();
  // Layout props go on the outer touchable so the item still sizes/places correctly inside rows.
  const { flex, width, alignSelf, margin, marginTop, marginBottom, marginLeft, marginRight, marginHorizontal, marginVertical, ...inner } = (StyleSheet.flatten(style) ?? {}) as ViewStyle;
  const outer: ViewStyle = { flex, width, alignSelf, margin, marginTop, marginBottom, marginLeft, marginRight, marginHorizontal, marginVertical };
  return (
    <Pressable onPress={onPress} onLongPress={onLongPress} disabled={disabled} onPressIn={() => to(scaleTo)} onPressOut={() => to(1)}
      accessibilityRole={accessibilityRole} accessibilityLabel={accessibilityLabel} accessibilityState={{ disabled: !!disabled }} style={outer}>
      <Animated.View {...(effects ? fx(effects) : {})} style={[inner, flex != null ? { flexGrow: 1 } : null, { transform: [{ scale: s }] }]}>{children}</Animated.View>
    </Pressable>
  );
}

type IconC = ComponentType<{ size?: number; color?: string; weight?: "thin" | "light" | "regular" | "bold" | "fill" | "duotone" }>;

/** Rounded square with a soft colour and an icon in the matching strong colour. */
export function IconTile({ icon: I, tone = "sand", size = 44 }: { icon: IconC; tone?: Tint; size?: number }) {
  const [bg, fg] = tint[tone];
  return (
    <View style={{ width: size, height: size, borderRadius: radius.md, backgroundColor: bg, alignItems: "center", justifyContent: "center" }}>
      <I size={size * 0.5} color={fg} />
    </View>
  );
}

/** Small pill with a number, e.g. "3". */
export function CountPill({ n, tone = "rose" }: { n: number | string; tone?: Tint }) {
  const [bg, fg] = tint[tone];
  return (
    <View style={{ minWidth: 24, height: 22, borderRadius: 6, paddingHorizontal: 7, backgroundColor: bg, alignItems: "center", justifyContent: "center" }}>
      <Text style={{ fontSize: 13, fontWeight: "700", color: fg }}>{n}</Text>
    </View>
  );
}

/* ---------------- Toasts ---------------- */

type ToastMsg = { id: number; text: string; kind: "success" | "error" | "info" };
let toasts: ToastMsg[] = [];
const toastListeners = new Set<() => void>();
const emit = () => toastListeners.forEach((l) => l());

/** Show a short message at the top of the screen. Call from anywhere. */
export function toast(text: string, kind: ToastMsg["kind"] = "success") {
  const id = Date.now() + Math.random();
  toasts = [...toasts.slice(-2), { id, text, kind }];
  emit();
  buzz(kind === "error" ? "warning" : "success");
  setTimeout(() => { toasts = toasts.filter((t) => t.id !== id); emit(); }, 3200);
}

function ToastItem({ t }: { t: ToastMsg }) {
  const [v] = useState(() => new Animated.Value(0));
  useEffect(() => { Animated.spring(v, { toValue: 1, useNativeDriver: ND, speed: 14, bounciness: 8 }).start(); }, [v]);
  const Icon = t.kind === "error" ? WarningCircle : CheckCircle;
  const fg = t.kind === "error" ? "#ff8a80" : t.kind === "success" ? "#7be0a8" : color.bg;
  return (
    <Animated.View style={[shadow, {
      flexDirection: "row", alignItems: "center", gap: space(3), backgroundColor: color.ink, borderRadius: radius.md,
      paddingVertical: space(3.5), paddingHorizontal: space(4), maxWidth: 520, width: "100%", alignSelf: "center",
      opacity: v, transform: [{ translateY: v.interpolate({ inputRange: [0, 1], outputRange: [-30, 0] }) }, { scale: v.interpolate({ inputRange: [0, 1], outputRange: [0.95, 1] }) }],
    }]}>
      <Icon size={22} color={fg} weight="fill" />
      <Text style={[type.label, { color: color.bg, flex: 1, fontWeight: "500" }]}>{t.text}</Text>
    </Animated.View>
  );
}

/** Mount once near the root. */
export function ToastHost() {
  const list = useSyncExternalStore((l) => { toastListeners.add(l); return () => { toastListeners.delete(l); }; }, () => toasts, () => toasts);
  const insets = useSafeAreaInsets();
  if (!list.length) return null;
  return (
    <View pointerEvents="none" style={{ position: "absolute", top: insets.top + space(2), left: space(4), right: space(4), gap: space(2), zIndex: 1000 }}>
      {list.map((t) => <ToastItem key={t.id} t={t} />)}
    </View>
  );
}

/* ---------------- Bottom sheet ---------------- */

export function Sheet({ open, onClose, title, children }: { open: boolean; onClose: () => void; title?: string; children: ReactNode }) {
  const [v] = useState(() => new Animated.Value(0));
  const [mounted, setMounted] = useState(open);
  const insets = useSafeAreaInsets();
  const wide = useWide();
  if (open && !mounted) setMounted(true);
  useEffect(() => {
    if (open) {
      Animated.spring(v, { toValue: 1, useNativeDriver: ND, speed: 16, bounciness: 4 }).start();
    } else {
      Animated.timing(v, { toValue: 0, duration: 180, useNativeDriver: ND }).start(() => setMounted(false));
    }
  }, [open, v]);
  if (!mounted) return null;
  return (
    <Modal transparent visible onRequestClose={onClose} animationType="none" statusBarTranslucent>
      <Animated.View style={{ flex: 1, backgroundColor: "#0a120d80", opacity: v }}>
        <Pressable style={{ flex: 1 }} onPress={onClose} accessibilityLabel="Close" />
      </Animated.View>
      <Animated.View style={{
        position: "absolute", left: 0, right: 0, bottom: 0, alignItems: "center", pointerEvents: "box-none",
        ...(wide ? { top: 0, justifyContent: "center", opacity: v } : null),
        transform: [{ translateY: v.interpolate({ inputRange: [0, 1], outputRange: [wide ? 12 : 500, 0] }) }],
      }}>
        <View style={{ width: "100%", maxWidth: wide ? 480 : 560, maxHeight: "90%", backgroundColor: color.bg, borderRadius: wide ? radius.lg : 0, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, paddingTop: space(wide ? 5 : 2.5) }}>
          {wide ? null : <View style={{ alignSelf: "center", width: 36, height: 4, borderRadius: 2, backgroundColor: color.line, marginBottom: space(3) }} />}
          {title ? (
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: space(3), paddingHorizontal: space(5) }}>
              <Text style={[type.h2, { color: color.ink }]}>{title}</Text>
              <Pressable onPress={onClose} hitSlop={10} accessibilityLabel="Close" style={{ width: 34, height: 34, borderRadius: radius.sm, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
                <X size={18} color={color.ink} weight="bold" />
              </Pressable>
            </View>
          ) : null}
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: space(5), paddingBottom: insets.bottom + space(6) }}>
            <NarrowContext.Provider value>{children}</NarrowContext.Provider>
          </ScrollView>
        </View>
      </Animated.View>
    </Modal>
  );
}

/** Row of shortcuts. Icon over label on phones, side by side on desktop. */
export function ActionGrid({ items }: { items: { icon: IconC; label: string; onPress: () => void }[] }) {
  const wide = useWide();
  return (
    <View style={{ flexDirection: "row", gap: space(wide ? 3 : 2) }}>
      {items.map(({ icon: I, label, onPress }) => (
        <Springy key={label} fx="hover" onPress={() => { buzz(); onPress(); }} accessibilityLabel={label} scaleTo={0.97}
          style={{ flex: 1, flexDirection: wide ? "row" : "column", alignItems: "center", justifyContent: wide ? "flex-start" : "center", gap: space(wide ? 3 : 1.5), minHeight: wide ? 56 : 78, paddingHorizontal: space(wide ? 4 : 1), backgroundColor: color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: color.line }}>
          <I size={22} color={color.accent} />
          <Text style={[type.small, { color: color.ink, fontWeight: "600", textAlign: "center" }]} numberOfLines={wide ? 1 : 2}>{label}</Text>
        </Springy>
      ))}
    </View>
  );
}

/** Thin animated progress bar. */
export function ProgressBar({ pct, dark, tone }: { pct: number | null; dark?: boolean; tone?: string }) {
  const [v] = useState(() => new Animated.Value(0));
  useEffect(() => {
    Animated.timing(v, { toValue: Math.max(0, Math.min(100, pct ?? 0)), duration: reduceMotion ? 0 : 400, easing: Easing.out(Easing.cubic), useNativeDriver: false }).start();
  }, [pct, v]);
  return (
    <View style={{ height: 6, borderRadius: 3, backgroundColor: dark ? "#ffffff2e" : color.cream, overflow: "hidden" }}>
      <Animated.View style={{ width: v.interpolate({ inputRange: [0, 100], outputRange: ["0%", "100%"] }), height: "100%", backgroundColor: tone ?? (dark ? "#9fd9b8" : color.accent), borderRadius: 3 }} />
    </View>
  );
}
