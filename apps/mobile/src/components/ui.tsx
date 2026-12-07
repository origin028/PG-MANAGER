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
import { CONTENT_MAX, useWide } from "@/lib/layout";
import { Springy } from "@/components/motion";
import { brandBlack, color, radius, shadow, space, type } from "@/lib/theme";
import { fx, WEB } from "@/lib/fx";

/** On web the ambient backdrop shows through screens; phones keep the solid page colour. */
const pageBg = () => (WEB ? "transparent" : color.bg);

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
      <View style={{ flex: 1, flexDirection: "row", backgroundColor: pageBg() }}>
        <View style={{ flex: 1.05, padding: space(4) }}>
          <View {...fx("page")} style={{ flex: 1, borderRadius: radius.lg + 6, overflow: "hidden", backgroundColor: color.cream }}>
            <View {...fx("parallax")} style={{ position: "absolute", top: "-8%", bottom: "-8%", left: 0, right: 0 }}>
              <Image source={photo} style={{ flex: 1 }} contentFit="cover" transition={400} accessible={false} />
            </View>
            <View pointerEvents="none" style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: "45%", ...(WEB ? { backgroundImage: "linear-gradient(to top, rgba(18,19,16,.55), transparent)" } as object : null) }} />
            <View {...fx("glass")} style={{ position: "absolute", left: space(6), bottom: space(6), right: space(6), maxWidth: 360, borderRadius: radius.md, padding: space(4), borderWidth: 1, borderColor: "rgba(255,255,255,.35)" }}>
              <Text style={[type.label, { color: color.ink }]}>Smart Group PGs</Text>
              <Text style={[type.small, { color: color.ink2, marginTop: 2 }]}>Real rooms, real residents. Everything for running your PGs in one place.</Text>
            </View>
          </View>
        </View>
        <ScrollView style={{ flex: 1 }} contentContainerStyle={{ flexGrow: 1, justifyContent: "center", paddingHorizontal: space(14), paddingVertical: space(12) }} keyboardShouldPersistTaps="handled">
          <View {...fx("page")} style={{ width: "100%", maxWidth: 440, alignSelf: "center" }}>{children}</View>
        </ScrollView>
        {overlay}
      </View>
    );
  }
  const body = padded
    ? wide
      ? { width: "100%" as const, maxWidth: narrow ? 520 : CONTENT_MAX, alignSelf: "center" as const, paddingHorizontal: space(10), paddingTop: narrow ? space(16) : space(6), paddingBottom: space(16) }
      : { paddingHorizontal: space(5), paddingBottom: space(10) }
    : undefined;
  return (
    <SafeAreaView style={[{ flex: 1, backgroundColor: pageBg() }]} edges={["top"]}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        {scroll ? (
          <ScrollView
            contentContainerStyle={body}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            refreshControl={onRefresh ? <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={color.ink} /> : undefined}
          >
            <View {...fx("page")}>{children}</View>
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
}

export function Title({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <View style={{ marginTop: space(4), marginBottom: space(5) }}>
      <Text style={[type.h1, { color: color.ink }]}>{children}</Text>
      {sub ? <Text style={[type.body, { color: color.ink3, marginTop: space(1) }]}>{sub}</Text> : null}
    </View>
  );
}

export function H2({ children, style }: { children: ReactNode; style?: object }) {
  return <Text style={[type.h2, { color: color.ink, marginTop: space(7), marginBottom: space(3) }, style]}>{children}</Text>;
}

export function Body({ children, muted, style }: { children: ReactNode; muted?: boolean; style?: object }) {
  return <Text style={[type.body, { color: muted ? color.ink3 : color.ink2 }, style]}>{children}</Text>;
}

export function Card({ children, style, onPress, tone = "white" }: { children: ReactNode; style?: ViewStyle; onPress?: () => void; tone?: "white" | "cream" | "black" }) {
  const bg = tone === "black" ? brandBlack : tone === "cream" ? color.cream : color.card;
  const lift = tone === "white" ? shadow : null;
  const edge = WEB && tone !== "black" ? { borderWidth: 1, borderColor: color.line } : null;
  const fxs = tone === "black" ? "spot glow" : tone === "white" ? "glass spot ring" : "spot";
  if (!onPress) return <View {...fx(fxs)} style={[s.card, lift, edge, { backgroundColor: bg }, style]}>{children}</View>;
  return (
    <Springy fx={`${fxs} lift`} onPress={() => { tap(); onPress(); }} scaleTo={0.975} style={[s.card, lift, edge, { backgroundColor: bg }, style]}>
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
  const off = disabled || loading;
  return (
    <Springy
      fx={variant === "primary" ? "sheen" : "press"}
      disabled={off}
      onPress={() => { tap(); onPress(); }}
      style={[s.btn, { backgroundColor: v.bg, borderColor: v.border, opacity: off ? 0.5 : 1 }, style]}
    >
      {loading ? <ActivityIndicator color={v.fg} /> : (
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
          {icon}
          <Text style={[type.label, { color: v.fg, fontSize: 16 }]}>{title}</Text>
        </View>
      )}
    </Springy>
  );
}

export function Field({ label, error, hint, onFocus, onBlur, ...p }: TextInputProps & { label: string; error?: string | null; hint?: string }) {
  const [focused, setFocused] = useState(false);
  return (
    <View style={{ marginBottom: space(4) }}>
      <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>{label}</Text>
      <TextInput
        placeholderTextColor={color.ink3}
        onFocus={(e) => { setFocused(true); onFocus?.(e); }}
        onBlur={(e) => { setFocused(false); onBlur?.(e); }}
        style={[
          s.input,
          { borderColor: color.line, backgroundColor: color.card, color: color.ink },
          focused ? { borderColor: color.accent, borderWidth: 1.5, ...(Platform.OS === "web" ? { outlineStyle: "none", boxShadow: `0 0 0 4px ${color.accentSoft}` } as object : null) } : null,
          error ? { borderColor: color.bad } : null,
          p.multiline ? { height: 110, paddingTop: 14, textAlignVertical: "top" } : null,
        ]}
        {...p}
      />
      {error ? <Text style={[type.small, { color: color.bad, marginTop: space(1.5) }]}>{error}</Text> : hint ? <Text style={[type.small, { color: color.ink3, marginTop: space(1.5) }]}>{hint}</Text> : null}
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
    <View style={{ backgroundColor: bg, borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4, alignSelf: "flex-start" }}>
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
  return (
    <View style={s.row}>
      <Text style={[type.body, { color: color.ink3 }]}>{label}</Text>
      <Text style={[type.body, { color: color.ink, fontWeight: "500", flexShrink: 1, textAlign: "right" }]}>{value}</Text>
    </View>
  );
}

export function Empty({ icon, title, body, action }: { icon?: ReactNode; title: string; body?: string; action?: ReactNode }) {
  return (
    <View {...fx("glass spot")} style={{ alignItems: "center", paddingVertical: space(12), paddingHorizontal: space(5), gap: space(2), backgroundColor: color.card, borderRadius: radius.lg, borderWidth: 1, borderColor: color.line }}>
      {icon ? (
        <View style={{ width: 72, height: 72, borderRadius: 36, backgroundColor: color.cream, alignItems: "center", justifyContent: "center", marginBottom: space(1) }}>
          {icon}
        </View>
      ) : null}
      <Text style={[type.h2, { color: color.ink, textAlign: "center" }]}>{title}</Text>
      {body ? <Text style={[type.body, { color: color.ink3, textAlign: "center", maxWidth: 300 }]}>{body}</Text> : null}
      {action ? <View style={{ marginTop: space(3) }}>{action}</View> : null}
    </View>
  );
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <View style={[s.card, { backgroundColor: color.badBg, gap: space(3) }]}>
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
      {Array.from({ length: n }, (_, i) => <Skeleton key={i} h={i === 0 ? 150 : 84} r={radius.lg} />)}
    </View>
  );
}

export function Segmented<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: space(2), paddingVertical: space(1) }}>
      {options.map((o) => {
        const on = o.value === value;
        return (
          <Pressable {...fx("press")} key={o.value} onPress={() => { tap(); onChange(o.value); }} style={[s.chip, { borderColor: color.line, backgroundColor: color.card }, on && { backgroundColor: color.ink, borderColor: color.ink }]}>
            <Text style={[type.label, { color: on ? color.bg : color.ink }]}>{o.label}</Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

/* Colors are read live (not baked into this module-scope stylesheet) so the light/dark toggle
 * in lib/theme-context.tsx — which mutates `color`'s keys and force-remounts the tree — actually
 * reaches these. See `safe`/`input`/`chip` call sites below, which merge the live color in. */
const s = StyleSheet.create({
  card: { borderRadius: radius.lg, padding: space(5) },
  btn: { height: 54, borderRadius: radius.pill, alignItems: "center", justifyContent: "center", paddingHorizontal: space(6), borderWidth: 1 },
  input: { height: 54, borderRadius: radius.md, borderWidth: 1, paddingHorizontal: space(4), fontSize: 16 },
  row: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: space(3), gap: space(4) },
  chip: { paddingHorizontal: space(4), height: 40, borderRadius: radius.pill, borderWidth: 1, justifyContent: "center" },
});
