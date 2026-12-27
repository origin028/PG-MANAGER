/**
 * Shared UI kit. Every screen is built from these so the whole app looks and behaves the same.
 */
import * as Haptics from "expo-haptics";
import { useEffect, useState, type ReactNode } from "react";
import {
  ActivityIndicator,
  Animated,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type TextInputProps,
  type ViewStyle,
} from "react-native";
import { Image, type ImageSource } from "expo-image";
import { SafeAreaView } from "react-native-safe-area-context";
import { CONTENT_MAX, MAX_FONT_SCALE, NarrowContext, useRoomy, useWide } from "@/lib/layout";
import { Springy } from "@/components/motion";
import { brandBlack, color, onBrandBlack, radius, space, type } from "@/lib/theme";
import { fx } from "@/lib/fx";

export const tap = () => {
  if (Platform.OS !== "web") Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
};

export function Screen({
  children,
  onRefresh,
  refreshing = false,
  scroll = true,
  padded = true,
  narrow = false,
  overlay,
  photo,
}: {
  children: ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
  scroll?: boolean;
  padded?: boolean;
  /** Forms (sign-in, sign-up): a centred column on desktop instead of full width. */
  narrow?: boolean;
  /** Floating things drawn above the scroll content (e.g. a "+" button). */
  overlay?: ReactNode;
  /** Sign-in style screens: on desktop, a real property photo fills the left half beside the form. */
  photo?: ImageSource;
}) {
  const wide = useWide();
  if (wide && photo) {
    return (
      <NarrowContext.Provider value>
        <View style={{ flex: 1, flexDirection: "row", backgroundColor: color.bg }}>
          <Image source={photo} style={{ flex: 1, backgroundColor: color.cream }} contentFit="cover" transition={300} accessible={false} />
          <ScrollView style={{ flex: 1 }} contentContainerStyle={{ flexGrow: 1, justifyContent: "center", paddingHorizontal: space(14), paddingVertical: space(12) }} keyboardShouldPersistTaps="handled">
            <View style={{ width: "100%", maxWidth: 420, alignSelf: "center" }}>{children}</View>
          </ScrollView>
          {overlay}
        </View>
      </NarrowContext.Provider>
    );
  }
  const body = padded
    ? wide
      ? { width: "100%" as const, maxWidth: narrow ? 520 : CONTENT_MAX, alignSelf: "center" as const, paddingHorizontal: space(8), paddingTop: narrow ? space(16) : space(4), paddingBottom: space(16) }
      : { paddingHorizontal: space(5), paddingBottom: space(10) }
    : undefined;
  const page = (
    <SafeAreaView style={[{ flex: 1, backgroundColor: color.bg }]} edges={["top"]}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        {scroll ? (
          <ScrollView
            contentContainerStyle={body}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            refreshControl={onRefresh ? <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={color.ink} /> : undefined}
          >
            {children}
          </ScrollView>
        ) : (
          <View style={[{ flex: 1 }, body]}>
            {children}
          </View>
        )}
      </KeyboardAvoidingView>
      {overlay}
    </SafeAreaView>
  );
  return narrow ? <NarrowContext.Provider value>{page}</NarrowContext.Provider> : page;
}

export function Title({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <View style={{ marginTop: space(3), marginBottom: space(4) }}>
      <Text style={[type.h1, { color: color.ink }]}>{children}</Text>
      {sub ? <Text style={[type.body, { color: color.ink3, marginTop: space(1) }]}>{sub}</Text> : null}
    </View>
  );
}

export function H2({ children, style }: { children: ReactNode; style?: object }) {
  return <Text style={[type.h2, { color: color.ink, marginTop: space(6), marginBottom: space(2.5) }, style]}>{children}</Text>;
}

export function Body({ children, muted, style }: { children: ReactNode; muted?: boolean; style?: object }) {
  return <Text style={[type.body, { color: muted ? color.ink3 : color.ink2 }, style]}>{children}</Text>;
}

export function Card({ children, style, onPress, tone = "white" }: { children: ReactNode; style?: ViewStyle; onPress?: () => void; tone?: "white" | "cream" | "black" }) {
  const bg = tone === "black" ? brandBlack : tone === "cream" ? color.cream : color.card;
  const edge = tone === "white" ? { borderWidth: 1, borderColor: color.line } : null;
  if (!onPress) return <View style={[s.card, edge, { backgroundColor: bg }, style]}>{children}</View>;
  return (
    <Springy fx={tone === "white" ? "hover" : "press"} onPress={() => { tap(); onPress(); }} scaleTo={0.985} style={[s.card, edge, { backgroundColor: bg }, style]}>
      {children}
    </Springy>
  );
}

export function Button({
  title,
  onPress,
  variant = "primary",
  loading,
  disabled,
  icon,
  style,
}: {
  title: string;
  onPress: () => void;
  variant?: "primary" | "secondary" | "ghost" | "danger";
  loading?: boolean;
  disabled?: boolean;
  icon?: ReactNode;
  style?: ViewStyle;
}) {
  const v = {
    primary: { bg: color.accent, fg: color.onAccent, border: color.accent },
    secondary: { bg: color.card, fg: color.ink, border: color.line },
    ghost: { bg: "transparent", fg: color.ink, border: "transparent" },
    danger: { bg: color.card, fg: color.bad, border: color.line },
  }[variant];
  const roomy = useRoomy();
  const off = disabled || loading;
  // A disabled button stays readable: a quiet filled shape rather than a faded one.
  const c = disabled && !loading ? { bg: color.cream, fg: color.ink3, border: color.line } : v;
  const placed = StyleSheet.flatten(style);
  const fit = roomy && placed?.flex == null && placed?.alignSelf == null && placed?.width == null ? { alignSelf: "flex-start" as const, minWidth: 150 } : null;
  return (
    <Springy
      fx="press"
      disabled={off}
      onPress={() => { tap(); onPress(); }}
      style={[s.btn, roomy ? { minHeight: 42 } : null, fit, { backgroundColor: c.bg, borderColor: c.border }, style]}
    >
      {loading ? <ActivityIndicator color={c.fg} /> : (
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), maxWidth: "100%" }}>
          {icon}
          {/* Two lines, not one: Kannada and Hindi labels run longer, and large text grows; wrap, don't clip. */}
          <Text style={[type.label, { color: c.fg, fontSize: roomy ? 14 : 15, textAlign: "center", flexShrink: 1 }]} numberOfLines={2} maxFontSizeMultiplier={MAX_FONT_SCALE}>{title}</Text>
        </View>
      )}
    </Springy>
  );
}

export function Field({ label, error, hint, onFocus, onBlur, ...p }: TextInputProps & { label: string; error?: string | null; hint?: string }) {
  const [focused, setFocused] = useState(false);
  const roomy = useRoomy();
  return (
    <View style={{ marginBottom: space(4), maxWidth: roomy ? 520 : undefined }}>
      <Text style={[type.label, { color: color.ink, marginBottom: space(1.5) }]}>{label}</Text>
      <TextInput
        accessibilityLabel={label}
        placeholderTextColor={color.ink3}
        maxFontSizeMultiplier={MAX_FONT_SCALE}
        onFocus={(e) => { setFocused(true); onFocus?.(e); }}
        onBlur={(e) => { setFocused(false); onBlur?.(e); }}
        style={[
          s.input,
          { borderColor: color.field, backgroundColor: color.card, color: color.ink },
          focused ? { borderColor: color.accent, ...(Platform.OS === "web" ? { outlineStyle: "none", boxShadow: `0 0 0 2px ${color.accent}` } as object : null) } : null,
          error ? { borderColor: color.bad } : null,
          p.multiline ? { minHeight: 110, paddingTop: 14, textAlignVertical: "top" } : null,
        ]}
        {...p}
      />
      {error ? <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={[type.small, { color: color.bad, marginTop: space(1.5) }]}>{error}</Text> : hint ? <Text style={[type.small, { color: color.ink3, marginTop: space(1.5) }]}>{hint}</Text> : null}
    </View>
  );
}

/** A function, not a module-scope object — reading `color.*` only when called means this
 * stays live across the light/dark toggle, instead of freezing today's hex values forever. */
const badgeTone = (): Record<string, [string, string]> => ({
  ok: [color.okBg, color.ok],
  warn: [color.warnBg, color.warn],
  bad: [color.badBg, color.bad],
  neutral: [color.cream, color.ink2],
});
export function Badge({ label, tone = "neutral" }: { label: string; tone?: keyof ReturnType<typeof badgeTone> }) {
  const [bg, fg] = badgeTone()[tone];
  return (
    <View style={{ backgroundColor: bg, borderRadius: 6, paddingHorizontal: 8, paddingVertical: 2, alignSelf: "flex-start" }}>
      <Text style={[type.small, { color: fg, fontWeight: "600" }]}>{label}</Text>
    </View>
  );
}

export function statusTone(status?: string): keyof ReturnType<typeof badgeTone> {
  const st = (status ?? "").toUpperCase();
  if (["PAID", "ACTIVE", "RESOLVED", "CLOSED", "SUCCESS", "APPROVED", "VERIFIED", "SETTLED"].includes(st)) return "ok";
  if (["OVERDUE", "REJECTED", "FAILED", "CANCELLED"].includes(st)) return "bad";
  if (["PENDING", "PARTIALLY_PAID", "OPEN", "IN_PROGRESS", "PENDING_APPROVAL", "SUBMITTED"].includes(st)) return "warn";
  return "neutral";
}
export const pretty = (v?: string) => (v ?? "").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

export function Row({ label, value }: { label: string; value: ReactNode }) {
  const roomy = useRoomy();
  return (
    <View style={[s.row, roomy ? { justifyContent: "flex-start" } : null]}>
      <Text style={[type.body, { color: color.ink3 }, roomy ? { width: 220 } : null]}>{label}</Text>
      <Text style={[type.body, { color: color.ink, fontWeight: "500", flexShrink: 1, textAlign: roomy ? "left" : "right" }]}>{value}</Text>
    </View>
  );
}

export function Empty({ icon, title, body, action }: { icon?: ReactNode; title: string; body?: string; action?: ReactNode }) {
  return (
    <View style={{ alignItems: "center", paddingVertical: space(10), paddingHorizontal: space(5), gap: space(1), backgroundColor: color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: color.line }}>
      {icon ? <View style={{ marginBottom: space(2) }}>{icon}</View> : null}
      <Text style={[type.h2, { color: color.ink, textAlign: "center" }]}>{title}</Text>
      {body ? <Text style={[type.body, { color: color.ink3, textAlign: "center", maxWidth: 360 }]}>{body}</Text> : null}
      {action ? <View style={{ marginTop: space(4) }}>{action}</View> : null}
    </View>
  );
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <View accessibilityRole="alert" accessibilityLiveRegion="assertive" style={[s.card, { backgroundColor: color.badBg, gap: space(3) }]}>
      <Text style={[type.body, { color: color.bad }]}>{message}</Text>
      {onRetry ? <Button title="Try again" variant="secondary" onPress={onRetry} /> : null}
    </View>
  );
}

/** Pulsing placeholder in the shape of the content that is loading. */
export function Skeleton({ h = 20, w = "100%", r = radius.sm, style }: { h?: number; w?: number | `${number}%`; r?: number; style?: ViewStyle }) {
  const [o] = useState(() => new Animated.Value(0.5));
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(o, { toValue: 1, duration: 700, useNativeDriver: Platform.OS !== "web" }),
      Animated.timing(o, { toValue: 0.5, duration: 700, useNativeDriver: Platform.OS !== "web" }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [o]);
  return <Animated.View {...fx("shimmer")} style={[{ height: h, width: w, borderRadius: r, backgroundColor: color.cream, opacity: o }, style]} />;
}

export function LoadingCards({ n = 3 }: { n?: number }) {
  return (
    <View style={{ gap: space(3) }}>
      {Array.from({ length: n }, (_, i) => <Skeleton key={i} h={i === 0 ? 120 : 72} r={radius.lg} />)}
    </View>
  );
}

/** One-of-a-few switch: a quiet track with the chosen option raised. Scrolls sideways if it must. */
export function Segmented<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} accessibilityRole="radiogroup" style={{ flexGrow: 0, maxWidth: "100%", alignSelf: "flex-start", borderRadius: radius.md, backgroundColor: color.cream }} contentContainerStyle={{ padding: 3, gap: 2 }}>
      {options.map((o) => {
        const on = o.value === value;
        return (
          <Pressable key={o.value} onPress={() => { tap(); onChange(o.value); }} accessibilityRole="radio" accessibilityState={{ checked: on, selected: on }} aria-checked={on}
            style={[s.chip, on ? { backgroundColor: color.card, borderColor: color.line } : null]}>
            <Text style={[type.label, { color: on ? color.ink : color.ink3 }]}>{o.label}</Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

/** Tappable choice (category, quick reply...). Selected ones take the accent. */
export function Choice({ label, on, onPress }: { label: string; on: boolean; onPress: () => void }) {
  return (
    <Pressable {...fx("hover")} onPress={() => { tap(); onPress(); }} accessibilityRole="button" accessibilityState={{ selected: on }}
      style={{ minHeight: 40, paddingHorizontal: space(3.5), borderRadius: radius.md, borderWidth: 1, justifyContent: "center", borderColor: on ? color.accent : color.line, backgroundColor: on ? color.accentSoft : color.card }}>
      <Text style={[type.label, { color: on ? color.accent : color.ink2 }]}>{label}</Text>
    </Pressable>
  );
}

/** Two to four headline numbers side by side, separated by hairlines. */
export function StatStrip({ items, tone = "white", style }: { items: { label: string; value: ReactNode; tone?: string }[]; tone?: "white" | "brand"; style?: ViewStyle }) {
  const wide = useWide();
  const brand = tone === "brand";
  const line = brand ? "#ffffff26" : color.line;
  return (
    <View style={[{ flexDirection: "row", backgroundColor: brand ? brandBlack : color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: brand ? brandBlack : color.line, paddingVertical: space(4) }, style]}>
      {items.map((it, i) => (
        <View key={it.label} style={{ flex: 1, paddingHorizontal: space(wide ? 5 : 3.5), borderLeftWidth: i ? 1 : 0, borderLeftColor: line }}>
          <Text style={{ fontSize: wide ? 24 : 20, lineHeight: wide ? 30 : 26, fontWeight: "700", letterSpacing: -0.5, color: it.tone ?? (brand ? onBrandBlack : color.ink), fontVariant: ["tabular-nums"] }} numberOfLines={1} adjustsFontSizeToFit maxFontSizeMultiplier={MAX_FONT_SCALE}>{it.value}</Text>
          <Text style={[type.small, { color: brand ? "#ffffffb8" : color.ink3 }]}>{it.label}</Text>
        </View>
      ))}
    </View>
  );
}

/* Colors are read live (not baked into this module-scope stylesheet) so the light/dark toggle
 * in lib/theme-context.tsx — which mutates `color`'s keys and force-remounts the tree — actually
 * reaches these. See `safe`/`input`/`chip` call sites below, which merge the live color in. */
const s = StyleSheet.create({
  card: { borderRadius: radius.lg, padding: space(4) },
  // minHeight, not height: with a large system text size the label grows and must not be clipped.
  btn: { minHeight: 48, paddingVertical: 10, borderRadius: radius.md, alignItems: "center", justifyContent: "center", paddingHorizontal: space(4), borderWidth: 1 },
  input: { minHeight: 46, borderRadius: radius.md, borderWidth: 1, paddingHorizontal: space(3.5), fontSize: 16 },
  row: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", paddingVertical: space(2.5), gap: space(4) },
  chip: { paddingHorizontal: space(3.5), minHeight: 36, paddingVertical: 6, borderRadius: radius.sm, borderWidth: 1, borderColor: "transparent", justifyContent: "center" },
});
