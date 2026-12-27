import { router, usePathname } from "expo-router";
import type { ReactNode } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import {
  Bed, Bell, Buildings, ChartBar, ChartLineUp, ChatCircleDots, Fingerprint, ForkKnife, Gear, House, IdentificationBadge,
  Megaphone, QrCode, Receipt, SignOut, User, Users, Wallet,
} from "@/components/icons";
import { Brand } from "@/components/brand";
import { confirmAction } from "@/components/kit";
import { useFeatures } from "@/lib/features";
import { useSession, type Role } from "@/lib/session";
import { color, radius, space, type } from "@/lib/theme";
import { fx } from "@/lib/fx";

type Item = { href: string; label: string; icon: typeof House; match?: string[]; disabled?: boolean; feature?: "attendance"; hint?: string };
const OWNER: { group?: string; items: Item[] }[] = [
  { items: [
    { href: "/owner", label: "Home", icon: House },
    { href: "/manage/notifications", label: "Alerts", icon: Bell },
    { href: "/owner/rooms", label: "Rooms & beds", icon: Bed, match: ["/manage/room"] },
    { href: "/owner/residents", label: "Residents", icon: Users, match: ["/manage/resident", "/manage/add-resident", "/manage/import-residents", "/manage/approvals", "/approve"] },
    { href: "/owner/money", label: "Payments", icon: Wallet, match: ["/manage/confirm-payments"] },
    { href: "/manage/properties", label: "Properties", icon: Buildings },
    { href: "/manage/finance", label: "Finance", icon: ChartBar },
    { href: "/manage/expenses", label: "Expenses", icon: Receipt },
    { href: "/manage/reports", label: "Reports", icon: ChartLineUp },
  ] },
  { group: "Day to day", items: [
    { href: "/manage/complaints", label: "Complaints", icon: ChatCircleDots },
    { href: "/manage/menu", label: "Food menu", icon: ForkKnife },
    { href: "/manage/announcements", label: "Announcements", icon: Megaphone },
    { href: "/manage/staff", label: "Staff", icon: IdentificationBadge },
    { href: "/manage/attendance", label: "Attendance", icon: Fingerprint, feature: "attendance" },
  ] },
  { group: "Setup", items: [
    { href: "/manage/join-qr", label: "Join QR code", icon: QrCode },
    { href: "/manage/settings", label: "Settings", icon: Gear },
  ] },
];
const RESIDENT: { group?: string; items: Item[] }[] = [
  { items: [
    { href: "/resident", label: "Home", icon: House, hint: "Your stay at a glance", match: ["/notifications"] },
    { href: "/resident/pay", label: "Rent", icon: Wallet, hint: "Pay and get invoices" },
    { href: "/resident/food", label: "Food", icon: ForkKnife, match: ["/meal-pass"], hint: "Menu and meal pass" },
    { href: "/resident/help", label: "Help", icon: ChatCircleDots, match: ["/new-complaint"], hint: "Report an issue" },
    { href: "/resident/me", label: "Me", icon: User, match: ["/call-management", "/complete-kyc"], hint: "Profile and security" },
  ] },
];
const KITCHEN: { group?: string; items: Item[] }[] = [
  { items: [
    { href: "/kitchen", label: "Scan", icon: QrCode, hint: "Check meal passes" },
    { href: "/kitchen/today", label: "Today", icon: ChartLineUp, hint: "Meals served so far" },
    { href: "/kitchen/menu", label: "Menu", icon: ForkKnife, hint: "Edit the weekly menu" },
  ] },
];

function isActive(path: string, it: Item) {
  const roots = ["/owner", "/resident", "/kitchen"];
  const exact = roots.includes(it.href) ? path === it.href : path === it.href || path.startsWith(`${it.href}/`);
  return exact || (it.match ?? []).some((m) => path === m || path.startsWith(`${m}/`));
}

/** Desktop sidebar + content area. Used only on wide browser windows. */
export function WebShell({ mode, children }: { mode: Role; children: ReactNode }) {
  const path = usePathname();
  const { me, signOut } = useSession();
  const nav = mode === "owner" ? OWNER : mode === "kitchen" ? KITCHEN : RESIDENT;
  const role = mode === "owner" ? "Owner" : mode === "kitchen" ? "Kitchen" : "Resident";
  const logoutLabel = mode === "resident" ? "Sign out" : "Logout";
  const features = useFeatures();
  const rich = mode !== "owner";
  const quick = mode === "kitchen"
    ? { title: "Serving now?", body: "Open the scanner and check each pass at the counter.", cta: "Scan a meal pass", href: "/kitchen", icon: QrCode }
    : { title: "Going to eat?", body: "Show your meal pass at the kitchen counter.", cta: "Show meal pass", href: "/meal-pass", icon: QrCode };
  const QuickIcon = quick.icon;

  return (
    <View style={{ flex: 1, flexDirection: "row", backgroundColor: color.bg }}>
      <View style={{ width: rich ? 272 : 236, backgroundColor: color.card, borderRightWidth: 1, borderRightColor: color.line }}>
        <View style={{ paddingHorizontal: space(5), paddingTop: space(6), paddingBottom: space(rich ? 6 : 4) }}>
          <Brand suffix={mode === "owner" ? "Admin" : "PGs"} size={rich ? 18 : 14} sub={role} />
        </View>
        {rich ? <Text style={[type.small, { color: color.ink3, fontWeight: "700", letterSpacing: 0.6, paddingHorizontal: space(6), marginBottom: space(2) }]}>MENU</Text> : null}
        <ScrollView contentContainerStyle={{ paddingHorizontal: space(3), paddingBottom: space(6) }}>
          {nav.map((g, gi) => (
            <View key={gi} style={{ marginBottom: space(3) }}>
              {g.group ? <Text style={[type.small, { color: color.ink3, fontWeight: "600", paddingHorizontal: space(3), marginBottom: space(1) }]}>{g.group}</Text> : null}
              {g.items.filter((it) => !it.feature || features[it.feature]).map((it) => {
                const on = !it.disabled && isActive(path, it);
                const Icon = it.icon;
                if (rich) {
                  return (
                    <Pressable {...fx("nav")} key={it.href} onPress={() => router.push(it.href as never)} accessibilityRole="link" accessibilityState={{ selected: on }}
                      style={{ flexDirection: "row", alignItems: "center", gap: space(3), minHeight: 58, paddingHorizontal: space(3), marginBottom: space(1), borderRadius: radius.md, backgroundColor: on ? color.accentSoft : "transparent" }}>
                      {on ? <View style={{ position: "absolute", left: 0, top: 14, bottom: 14, width: 3, borderRadius: 2, backgroundColor: color.accent }} /> : null}
                      <View {...fx("navtile")} style={{ width: 38, height: 38, borderRadius: radius.sm + 2, alignItems: "center", justifyContent: "center", backgroundColor: on ? color.accent : color.cream }}>
                        <Icon size={20} color={on ? "#fff" : color.ink2} weight={on ? "fill" : "regular"} />
                      </View>
                      <View style={{ flex: 1 }}>
                        <Text style={[type.label, { fontSize: 15, color: on ? color.accent : color.ink, fontWeight: on ? "700" : "600" }]}>{it.label}</Text>
                        {it.hint ? <Text style={[type.small, { color: color.ink3, marginTop: 1 }]} numberOfLines={1}>{it.hint}</Text> : null}
                      </View>
                    </Pressable>
                  );
                }
                return (
                  <Pressable {...fx("press")} key={it.href} disabled={it.disabled} onPress={() => router.push(it.href as never)} accessibilityRole="link"
                    style={(state) => ({ flexDirection: "row", alignItems: "center", gap: space(3), height: 34, paddingHorizontal: space(3), borderRadius: radius.sm, backgroundColor: on ? color.accentSoft : (state as { hovered?: boolean }).hovered ? color.cream : "transparent" })}>
                    <Icon size={18} color={it.disabled ? color.ink3 : on ? color.accent : color.ink2} weight={on ? "fill" : "regular"} />
                    <Text style={[type.label, { color: it.disabled ? color.ink3 : on ? color.accent : color.ink2, fontWeight: on ? "600" : "500", flex: 1 }]}>{it.label}</Text>
                    {it.disabled ? (
                      <View style={{ backgroundColor: color.cream, borderRadius: radius.pill, paddingHorizontal: 8, paddingVertical: 2 }}>
                        <Text style={[type.small, { color: color.ink3, fontSize: 11, fontWeight: "600" }]}>Soon</Text>
                      </View>
                    ) : null}
                  </Pressable>
                );
              })}
            </View>
          ))}
          {rich ? (
            <Pressable {...fx("lift")} onPress={() => router.push(quick.href as never)} accessibilityRole="button"
              style={{ marginTop: space(3), marginHorizontal: space(1), borderRadius: radius.lg, backgroundColor: "#143d2c", padding: space(4), gap: space(2) }}>
              <View style={{ width: 40, height: 40, borderRadius: radius.sm + 2, backgroundColor: "#ffffff1f", alignItems: "center", justifyContent: "center" }}>
                <QuickIcon size={22} color="#fff" weight="bold" />
              </View>
              <Text style={[type.label, { color: "#fff", fontSize: 15, marginTop: space(1) }]}>{quick.title}</Text>
              <Text style={[type.small, { color: "#c2e0d0" }]}>{quick.body}</Text>
              <View style={{ marginTop: space(2), alignSelf: "flex-start", backgroundColor: "#fff", borderRadius: radius.pill, paddingHorizontal: space(3.5), paddingVertical: space(2) }}>
                <Text style={[type.small, { color: "#143d2c", fontWeight: "700" }]}>{quick.cta}</Text>
              </View>
            </Pressable>
          ) : null}
        </ScrollView>
        <View style={{ borderTopWidth: 1, borderTopColor: color.line, padding: space(4), flexDirection: "row", alignItems: "center", gap: space(3) }}>
          <Pressable {...fx("nav")} disabled={mode !== "resident"} onPress={() => router.push("/resident/me")} accessibilityRole={mode === "resident" ? "link" : undefined}
            style={{ flex: 1, flexDirection: "row", alignItems: "center", gap: space(3), borderRadius: radius.sm, padding: space(1), margin: -space(1) }}>
            <View style={{ width: 38, height: 38, borderRadius: 19, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
              <Text style={[type.label, { color: color.accent }]}>{(me?.full_name ?? "?").split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</Text>
            </View>
            <View style={{ flex: 1 }}>
              <Text style={[type.label, { color: color.ink }]} numberOfLines={1}>{me?.full_name}</Text>
              <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{me?.email ?? me?.phone}</Text>
            </View>
          </Pressable>
          <Pressable onPress={() => confirmAction(`${logoutLabel}?`, "", logoutLabel, signOut)} hitSlop={8} accessibilityLabel={logoutLabel}>
            <SignOut size={20} color={color.ink2} />
          </Pressable>
        </View>
      </View>
      <View style={{ flex: 1 }}>{children}</View>
    </View>
  );
}
