/**
 * Building blocks for the owner console: page header with back/action, list rows, sections,
 * confirm dialogs and choice pickers. Keeps every management screen consistent and short.
 */
import { Image as ExpoImage } from "expo-image";
import { router, usePathname, type Href } from "expo-router";
import { useState, type ReactNode } from "react";
import { Alert, Platform, Pressable, Text, View } from "react-native";
import { ArrowLeft, Buildings, CaretDown, CaretRight, Check } from "phosphor-react-native";
import { Sheet } from "@/components/motion";
import { Body, Button, Empty, ErrorBox, tap } from "@/components/ui";
import { fx } from "@/lib/fx";
import { useWide } from "@/lib/layout";
import { propertiesError, reloadProperties } from "@/lib/owner";
import { color, radius, space, type } from "@/lib/theme";

/** Screens the desktop sidebar links to directly, so they need no back button there. */
const TOP_LEVEL = /^\/manage\/(notifications|properties|finance|expenses|reports|complaints|menu|announcements|staff|attendance|leads|join-qr|kitchen|settings)$/;

/** Back, or to `home` when there is nothing to go back to (page refreshed, or opened from a link). */
export const goBack = (home: Href) => (router.canGoBack() ? router.back() : router.replace(home));

export function Header({ title, sub, action, back = true }: { title: string; sub?: string; action?: ReactNode; back?: boolean }) {
  const wide = useWide();
  const path = usePathname();
  const showBack = back && !(wide && TOP_LEVEL.test(path));
  return (
    <View style={{ marginTop: space(3), marginBottom: space(4), flexDirection: "row", alignItems: "center", gap: space(3) }}>
      {showBack ? (
        <Pressable {...fx("hover")} onPress={() => goBack(path.startsWith("/manage") || path.startsWith("/approve") ? "/owner" : "/")} hitSlop={8} accessibilityRole="button" accessibilityLabel="Back"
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

/** The PG a screen is showing. Shows only the chosen one; tap to switch. */
export function PropertyPicker({ props, value, onChange }: { props: { id: string; name: string }[]; value: string | null; onChange: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  if (props.length < 2) return null;
  const current = props.find((p) => p.id === value);
  return (
    <View style={{ alignSelf: "flex-start", maxWidth: "100%", marginBottom: space(4) }}>
      <Pressable {...fx("hover")} onPress={() => { tap(); setOpen(true); }} accessibilityRole="button" accessibilityLabel={`Showing ${current?.name ?? "no PG"}. Change PG`}
        style={{ flexDirection: "row", alignItems: "center", gap: space(2), height: 40, paddingHorizontal: space(3), borderRadius: radius.md, borderWidth: 1, borderColor: color.line, backgroundColor: color.card }}>
        <Buildings size={18} color={color.accent} />
        <Text style={[type.label, { color: color.ink, flexShrink: 1 }]} numberOfLines={1}>{current?.name ?? "Choose a PG"}</Text>
        <CaretDown size={14} color={color.ink3} weight="bold" />
      </Pressable>
      <Sheet open={open} onClose={() => setOpen(false)} title="Choose a PG">
        {props.map((p, i) => (
          <Pressable key={p.id} {...fx("row")} onPress={() => { tap(); onChange(p.id); setOpen(false); }} accessibilityRole="button" accessibilityState={{ selected: p.id === value }}
            style={{ flexDirection: "row", alignItems: "center", gap: space(3), minHeight: 50, borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
            <Text style={[type.body, { color: color.ink, flex: 1, fontWeight: p.id === value ? "600" : "400" }]}>{p.name}</Text>
            {p.id === value ? <Check size={18} color={color.accent} weight="bold" /> : null}
          </Pressable>
        ))}
      </Sheet>
    </View>
  );
}

export function SmallButton({ label, onPress, tone = "dark", icon }: { label: string; onPress: () => void; tone?: "dark" | "light" | "danger"; icon?: ReactNode }) {
  const bg = tone === "dark" ? color.accent : color.card;
  const fg = tone === "dark" ? color.onAccent : tone === "danger" ? color.bad : color.ink;
  return (
    <Pressable {...fx("press")} accessibilityRole="button" onPress={() => { tap(); onPress(); }} style={({ pressed }) => ({ flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 6, height: 38, paddingHorizontal: space(3), borderRadius: radius.md, backgroundColor: bg, borderWidth: 1, borderColor: tone === "dark" ? color.accent : color.line, transform: [{ scale: pressed ? 0.98 : 1 }] })}>
      {icon}
      <Text style={[type.label, { color: fg }]}>{label}</Text>
    </Pressable>
  );
}

export function ListRow({ title, sub, right, onPress, leading }: { title: string; sub?: string; right?: ReactNode; onPress?: () => void; leading?: ReactNode }) {
  const body = (
    <View style={{ flexDirection: "row", alignItems: "center", gap: space(3), paddingVertical: space(3), minHeight: 56 }}>
      {leading}
      <View style={{ flex: 1 }}>
        <Text style={[type.label, { color: color.ink, fontSize: 15 }]} numberOfLines={1}>{title}</Text>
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

/** Native confirm on iOS/Android, window.confirm on web. */
export function confirmAction(title: string, message: string, confirmLabel: string, onConfirm: () => void, destructive = true) {
  if (Platform.OS === "web") {
    if (globalThis.confirm?.(`${title}\n\n${message}`)) onConfirm();
    return;
  }
  Alert.alert(title, message, [{ text: "Cancel", style: "cancel" }, { text: confirmLabel, style: destructive ? "destructive" : "default", onPress: onConfirm }]);
}

const ACRONYMS: Record<string, string> = { UPI: "UPI", KYC: "KYC", PAN: "PAN", CASH: "Cash", BANK_TRANSFER: "Bank transfer" };
export const nice = (s?: string | null) => ACRONYMS[s ?? ""] ?? (s ?? "").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
export const digits = (s: string) => s.replace(/\D/g, "");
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
