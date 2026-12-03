import { router, useFocusEffect } from "expo-router";
import { useCallback, useMemo, useState } from "react";
import { Linking, Pressable, TextInput, View } from "react-native";
import { MagnifyingGlass, Phone, Plus, UserCheck, Users, X } from "phosphor-react-native";
import { Reveal } from "@/components/motion";
import { Header, Initials, ListRow, SmallButton, nice } from "@/components/kit";
import { Badge, Body, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, statusTone } from "@/components/ui";
import { listOf, useProperties } from "@/lib/owner";
import { color, onBrandBlack, radius, space } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type R = { id: string; full_name: string; phone: string; room_number?: string; bed_number?: string; status: string; kyc_status?: string; portal_enabled?: boolean; kyc_days_left?: number | null };

export default function ResidentsTab() {
  const { props, current } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const [status, setStatus] = useState("ACTIVE");
  const [q, setQ] = useState("");
  const list = useData<{ items: R[] }>(`/residents?status=${status}&page_size=100${current ? `&property_id=${current}` : ""}`);
  const pending = useData<{ items: unknown[] }>("/residents/pending-approvals");
  const reloadList = list.reload;
  const reloadPending = pending.reload;
  useFocusEffect(useCallback(() => { reloadList(); reloadPending(); }, [reloadList, reloadPending]));

  const items = useMemo(() => {
    const all = listOf<R>(list.data as never);
    const t = q.trim().toLowerCase();
    return t ? all.filter((r) => r.full_name.toLowerCase().includes(t) || r.phone.includes(t) || (r.room_number ?? "").includes(t)) : all;
  }, [list.data, q]);
  const waiting = listOf(pending.data as never).length;

  return (
    <Screen onRefresh={() => { list.reload(); pending.reload(); }} refreshing={list.refreshing}>
      <Header back={false} title="Residents" sub={currentProp ? `${currentProp.name} · ${items.length} ${items.length === 1 ? "person" : "people"}` : (items.length && !list.loading ? `${items.length} ${items.length === 1 ? "person" : "people"}${q ? " found" : ""}` : undefined)} action={<SmallButton label="Add" icon={<Plus size={16} color={color.bg} weight="bold" />} onPress={() => router.push(current ? { pathname: "/manage/add-resident", params: { property: current } } : "/manage/add-resident")} />} />
      {waiting ? (
        <Card tone="black" onPress={() => router.push("/manage/approvals")} style={{ flexDirection: "row", alignItems: "center", gap: space(3), marginBottom: space(4) }}>
          <UserCheck size={26} color={onBrandBlack} />
          <Body style={{ color: onBrandBlack, flex: 1 }}>{waiting} new {waiting === 1 ? "sign-up" : "sign-ups"} waiting for approval</Body>
        </Card>
      ) : null}
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), height: 50, marginBottom: space(3) }}>
        <MagnifyingGlass size={18} color={color.ink3} />
        <TextInput value={q} onChangeText={setQ} placeholder="Search name, phone or room" placeholderTextColor={color.ink3} style={{ flex: 1, fontSize: 16, color: color.ink }} />
        {q ? <Pressable onPress={() => setQ("")} hitSlop={10} accessibilityLabel="Clear search" style={{ width: 24, height: 24, borderRadius: 12, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}><X size={13} color={color.ink} weight="bold" /></Pressable> : null}
      </View>
      <Segmented value={status} onChange={setStatus} options={[{ value: "ACTIVE", label: "Living here" }, { value: "NOTICE_PERIOD", label: "On notice" }, { value: "CHECKED_OUT", label: "Moved out" }]} />
      <View style={{ height: space(3) }} />
      {list.loading ? <LoadingCards /> : list.error ? <ErrorBox message={list.error} onRetry={list.reload} /> : items.length ? (
        <Card style={{ paddingVertical: space(1) }}>
          {items.map((r, i) => (
            <Reveal key={r.id} index={i} from={8}>
            <ListRow leading={<Initials name={r.full_name} />} title={r.full_name}
              sub={`${r.room_number ? `Room ${r.room_number} · Bed ${r.bed_number}` : "No bed"} · ${r.phone}`}
              right={r.portal_enabled === false ? <Badge label="Access paused" tone="bad" />
                : r.kyc_status === "SUBMITTED" ? <Badge label="KYC to check" tone="warn" />
                : r.kyc_status && r.kyc_status !== "VERIFIED" ? <Badge label={r.kyc_days_left != null ? `KYC · ${r.kyc_days_left}d left` : `KYC ${nice(r.kyc_status).toLowerCase()}`} tone={r.kyc_days_left != null && r.kyc_days_left <= 2 ? "bad" : statusTone(r.kyc_status)} />
                : <Pressable onPress={() => Linking.openURL(`tel:${r.phone}`).catch(() => {})} hitSlop={8} accessibilityLabel={`Call ${r.full_name}`}
                    style={({ pressed }) => ({ width: 36, height: 36, borderRadius: 18, backgroundColor: color.cream, alignItems: "center", justifyContent: "center", opacity: pressed ? 0.6 : 1 })}>
                    <Phone size={17} color={color.ink} weight="fill" />
                  </Pressable>}
              onPress={() => router.push({ pathname: "/manage/resident/[id]", params: { id: r.id } })} />
            </Reveal>
          ))}
        </Card>
      ) : <Empty icon={<Users size={44} color={color.ink} weight="light" />} title={q ? "No matches" : "No residents here"} />}
    </Screen>
  );
}
