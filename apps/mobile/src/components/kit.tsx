/**
 * Building blocks for the owner console: page header with back/action, list rows, sections,
 * confirm dialogs and choice pickers. Keeps every management screen consistent and short.
 */
import { Image as ExpoImage } from "expo-image";
import { router, usePathname, type Href } from "expo-router";
import { useEffect, useState, type ReactNode } from "react";
import { Alert, Animated, Easing, Modal, Platform, Pressable, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { ArrowLeft, Buildings, CaretDown, CaretRight, Check, X } from "@/components/icons";
import { Sheet } from "@/components/motion";
import { Body, Button, Card, Empty, ErrorBox, Field, tap } from "@/components/ui";
import { fx } from "@/lib/fx";
import { MAX_FONT_SCALE, useWide } from "@/lib/layout";
import { propertiesError, reloadProperties } from "@/lib/owner";
import { color, radius, space, type } from "@/lib/theme";

/** Screens the desktop sidebar links to directly, so they need no back button there. */
const TOP_LEVEL = /^\/manage\/(notifications|properties|finance|expenses|reports|complaints|menu|announcements|staff|attendance|leads|join-qr|kitchen|settings)$/;

/** Back, or to `home` when there is nothing to go back to (page refreshed, or opened from a link). */
export const goBack = (home: Href) => (router.canGoBack() ? router.back() : router.replace(home));

export function Header({ title, sub, action, back = true, onBack }: { title: string; sub?: string; action?: ReactNode; back?: boolean; onBack?: () => void }) {
  const wide = useWide();
  const path = usePathname();
  const showBack = back && (!!onBack || !(wide && TOP_LEVEL.test(path)));
  return (
    <View style={{ marginTop: space(3), marginBottom: space(4), flexDirection: "row", alignItems: "center", gap: space(3) }}>
      {showBack ? (
        <Pressable {...fx("hover")} onPress={() => (onBack ? onBack() : goBack(path.startsWith("/manage") || path.startsWith("/approve") ? "/owner" : "/"))} hitSlop={8} accessibilityRole="button" accessibilityLabel="Back"
          style={{ width: 38, height: 38, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, backgroundColor: color.card, alignItems: "center", justifyContent: "center", alignSelf: "flex-start" }}>
          <ArrowLeft size={18} color={color.ink} weight="bold" />
        </Pressable>
      ) : null}
      <View style={{ flex: 1 }}>
        <Text style={[type.h1, { color: color.ink }]} accessibilityRole="header">{title}</Text>
        {sub ? <Body muted style={{ marginTop: 2 }}>{sub}</Body> : null}
      </View>
      {action ? <View style={{ alignSelf: "flex-start" }}>{action}</View> : null}
    </View>
  );
}

/** Side drawer overlay (used for Select PG drawer). Works on Android, iOS, and web. */
export function Drawer({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const [anim] = useState(() => new Animated.Value(0));
  const [mounted, setMounted] = useState(open);
  const insets = useSafeAreaInsets();
  if (open && !mounted) setMounted(true);
  useEffect(() => {
    if (open) {
      Animated.timing(anim, { toValue: 1, duration: 220, easing: Easing.out(Easing.cubic), useNativeDriver: Platform.OS !== "web" }).start();
    } else {
      Animated.timing(anim, { toValue: 0, duration: 180, easing: Easing.in(Easing.cubic), useNativeDriver: Platform.OS !== "web" }).start(() => setMounted(false));
    }
  }, [open, anim]);
  if (!mounted) return null;
  return (
    <Modal transparent visible onRequestClose={onClose} animationType="none" statusBarTranslucent>
      <View style={{ flex: 1, flexDirection: "row" }}>
        <Animated.View style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0, backgroundColor: "#0a120d80", opacity: anim }}>
          <Pressable style={{ flex: 1 }} onPress={onClose} accessibilityLabel="Close drawer" />
        </Animated.View>
        <Animated.View
          style={{
            width: 300,
            maxWidth: "84%",
            height: "100%",
            backgroundColor: color.card,
            borderRightWidth: 1,
            borderRightColor: color.line,
            paddingTop: insets.top + space(4),
            paddingBottom: insets.bottom + space(4),
            transform: [{ translateX: anim.interpolate({ inputRange: [0, 1], outputRange: [-320, 0] }) }],
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: space(5), paddingBottom: space(3), borderBottomWidth: 1, borderBottomColor: color.line }}>
            <Text style={[type.h2, { color: color.ink }]}>{title}</Text>
            <Pressable onPress={onClose} hitSlop={10} accessibilityLabel="Close" style={{ width: 34, height: 34, borderRadius: radius.sm, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
              <X size={18} color={color.ink} weight="bold" />
            </Pressable>
          </View>
          <ScrollView contentContainerStyle={{ paddingHorizontal: space(4), paddingVertical: space(2) }}>
            {children}
          </ScrollView>
        </Animated.View>
      </View>
    </Modal>
  );
}

/** The PG a screen is showing. Shows only the chosen one; tap to switch. */
export function PropertyPicker({
  props,
  value,
  onChange,
  variant = "sheet",
  alwaysShow = false,
  placeholder = "Select PG",
  drawerTitle = "Select PG",
}: {
  props: { id: string; name: string }[];
  value: string | null;
  onChange: (id: string) => void;
  variant?: "sheet" | "drawer";
  alwaysShow?: boolean;
  placeholder?: string;
  drawerTitle?: string;
}) {
  const [open, setOpen] = useState(false);
  if (!alwaysShow && props.length < 2) return null;
  if (alwaysShow && props.length === 0) return null;
  const current = props.find((p) => p.id === value);
  const options = props.map((p, i) => (
    <Pressable key={p.id} {...fx("row")} onPress={() => { tap(); onChange(p.id); setOpen(false); }} accessibilityRole="button" accessibilityState={{ selected: p.id === value }}
      style={{ flexDirection: "row", alignItems: "center", gap: space(3), minHeight: 50, paddingHorizontal: variant === "drawer" ? space(2) : 0, borderRadius: radius.sm, backgroundColor: variant === "drawer" && p.id === value ? color.accentSoft : "transparent", borderTopWidth: variant === "drawer" ? 0 : i ? 1 : 0, borderTopColor: color.line }}>
      <Buildings size={18} color={p.id === value ? color.accent : color.ink3} />
      <Text style={[type.body, { color: p.id === value && variant === "drawer" ? color.accent : color.ink, flex: 1, fontWeight: p.id === value ? "600" : "400" }]}>{p.name}</Text>
      {p.id === value ? <Check size={18} color={color.accent} weight="bold" /> : null}
    </Pressable>
  ));
  return (
    <View style={{ alignSelf: "flex-start", maxWidth: "100%", marginBottom: space(4) }}>
      <Pressable {...fx("hover")} onPress={() => { tap(); setOpen(true); }} accessibilityRole="button" accessibilityLabel={`Showing ${current?.name ?? "no PG"}. ${placeholder}`}
        style={{ flexDirection: "row", alignItems: "center", gap: space(2), minHeight: 40, paddingVertical: space(1.5), paddingHorizontal: space(3), borderRadius: radius.md, borderWidth: 1, borderColor: color.line, backgroundColor: color.card }}>
        <Buildings size={18} color={color.accent} />
        <Text style={[type.label, { color: color.ink, flexShrink: 1 }]} numberOfLines={1}>{current?.name ?? placeholder}</Text>
        <CaretDown size={14} color={color.ink3} weight="bold" />
      </Pressable>
      {variant === "drawer" ? (
        <Drawer open={open} onClose={() => setOpen(false)} title={drawerTitle}>
          <View style={{ gap: space(1) }}>{options}</View>
        </Drawer>
      ) : (
        <Sheet open={open} onClose={() => setOpen(false)} title="Choose a PG">
          {options}
        </Sheet>
      )}
    </View>
  );
}

export function SmallButton({ label, onPress, tone = "dark", icon }: { label: string; onPress: () => void; tone?: "dark" | "light" | "danger"; icon?: ReactNode }) {
  const bg = tone === "dark" ? color.accent : color.card;
  const fg = tone === "dark" ? color.onAccent : tone === "danger" ? color.bad : color.ink;
  return (
    <Pressable {...fx("press")} accessibilityRole="button" onPress={() => { tap(); onPress(); }} style={({ pressed }) => ({ flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 6, minHeight: 38, paddingVertical: space(1.5), paddingHorizontal: space(3), borderRadius: radius.md, backgroundColor: bg, borderWidth: 1, borderColor: tone === "dark" ? color.accent : color.line, transform: [{ scale: pressed ? 0.98 : 1 }] })}>
      {icon}
      <Text style={[type.label, { color: fg, flexShrink: 1 }]} maxFontSizeMultiplier={MAX_FONT_SCALE}>{label}</Text>
    </Pressable>
  );
}

export function ListRow({ title, sub, right, onPress, leading }: { title: string; sub?: string; right?: ReactNode; onPress?: () => void; leading?: ReactNode }) {
  const body = (
    <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), minHeight: 56 }}>
      {leading}
      <View style={{ flex: 1 }}>
        <Text style={[type.label, { color: color.ink, fontSize: 15 }]} numberOfLines={2}>{title}</Text>
        {sub ? <Text style={[type.small, { color: color.ink3, marginTop: 1 }]} numberOfLines={2}>{sub}</Text> : null}
      </View>
      {right}
      {onPress ? <CaretRight size={16} color={color.ink3} /> : null}
    </View>
  );
  return onPress ? <Pressable {...fx("row")} accessibilityRole="button" onPress={() => { tap(); onPress(); }} style={{ marginHorizontal: -space(2), paddingHorizontal: space(2), borderRadius: radius.sm }}>{body}</Pressable> : body;
}

export function Divider() {
  return <View style={{ height: 1, backgroundColor: color.line }} />;
}

/** Round avatar with initials. */
export function Initials({ name, size = 40 }: { name: string; size?: number }) {
  return (
    <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
      <Text style={[type.label, { color: color.accent, fontSize: Math.round(size * 0.34) }]}>{name.split(" ").filter(Boolean).map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</Text>
    </View>
  );
}

/** Profile avatar: the resident's own photo when they have one, otherwise initials. */
export function Avatar({ name, photoUrl, size = 42 }: { name: string; photoUrl?: string | null; size?: number }) {
  if (!photoUrl) return <Initials name={name} size={size} />;
  return <ExpoImage source={photoUrl} style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color.cream }} contentFit="cover" />;
}

/** Owner-only "undo a mistake": a reason is required and goes in the activity log. Shown only to the owner
 * login (SUPER_ADMIN); the server refuses everyone else anyway. `onUndo` throws to show its message. */
export function UndoPanel({ role, title, body, action, onUndo, startOpen = false, onClose }: {
  role?: string; title: string; body: string; action: string; onUndo: (reason: string) => Promise<unknown>;
  startOpen?: boolean; onClose?: () => void;
}) {
  const [open, setOpenState] = useState(startOpen);
  const setOpen = (v: boolean) => { setOpenState(v); if (!v) onClose?.(); };
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (role !== "SUPER_ADMIN") return null;
  if (!open) return <Button title={`${action}...`} variant="ghost" onPress={() => setOpen(true)} style={{ marginTop: space(2) }} />;
  const go = async () => {
    setBusy(true); setError(null);
    try { await onUndo(reason.trim()); setReason(""); setOpen(false); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Card tone="cream" style={{ gap: space(2), marginTop: space(3) }}>
      <Text style={[type.label, { color: color.ink }]}>{title}</Text>
      <Body muted>{body}</Body>
      <Field label="Why? (saved in the activity log)" value={reason} onChangeText={setReason} placeholder="Recorded for the wrong resident" />
      {error ? <ErrorBox message={error} /> : null}
      <View style={{ flexDirection: "row", gap: space(2), flexWrap: "wrap" }}>
        <Button title={action} variant="danger" onPress={go} loading={busy} disabled={reason.trim().length < 5} />
        <Button title="Keep it" variant="ghost" onPress={() => { setOpen(false); setError(null); }} disabled={busy} />
      </View>
    </Card>
  );
}

/** Native confirm on iOS/Android, window.confirm on web. */
export function confirmAction(title: string, message: string, confirmLabel: string, onConfirm: () => void, destructive = true, cancelLabel = "Cancel") {
  if (Platform.OS === "web") {
    if (globalThis.confirm?.(`${title}\n\n${message}`)) onConfirm();
    return;
  }
  Alert.alert(title, message, [{ text: cancelLabel, style: "cancel" }, { text: confirmLabel, style: destructive ? "destructive" : "default", onPress: onConfirm }]);
}

const ACRONYMS: Record<string, string> = { UPI: "UPI", KYC: "KYC", PAN: "PAN", CASH: "Cash", BANK_TRANSFER: "Bank transfer" };
export const nice = (s?: string | null) => ACRONYMS[s ?? ""] ?? (s ?? "").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
export const digits = (s: string) => s.replace(/\D/g, "");
/** Whole rupees typed into a field: drops commas, spaces and ₹, and stops at a decimal point, so "16,000.00"
 * stays 16000 instead of becoming 1600000. Use for rent, deposits and salaries. */
export const wholeRupees = (s: string) => s.split(".")[0].replace(/\D/g, "").replace(/^0+(?=\d)/, "").slice(0, 9);
/** Rupees as typed, paise included: "1234.5" must not turn into "12345". */
export const money = (s: string) => s.replace(/[^\d.]/g, "").replace(/^(\d*\.?\d{0,2}).*$/, "$1");

/** Friendly interactive state shown on owner screens before any PG property has been added. */
export function NoPropertyState({ title = "No PG added yet", body = "Add your first PG property to get started." }: { title?: string; body?: string }) {
  const failed = propertiesError();
  if (failed) return <ErrorBox message={failed} onRetry={reloadProperties} />;
  return (
    <Empty
      icon={<Buildings size={36} color={color.ink} weight="light" />}
      title={title}
      body={body}
      action={<Button title="Add property" onPress={() => router.push("/manage/properties")} />}
    />
  );
}
