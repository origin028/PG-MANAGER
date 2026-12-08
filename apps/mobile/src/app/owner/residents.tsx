import { router, useFocusEffect } from "expo-router";
import { useCallback, useMemo, useState } from "react";
import { Linking, Pressable, TextInput, View } from "react-native";
import { MagnifyingGlass, Phone, Plus, UserCheck, Users, X } from "phosphor-react-native";
import { Reveal } from "@/components/motion";
import { Header, Initials, ListRow, NoPropertyState, SmallButton, nice } from "@/components/kit";
import { Badge, Body, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, statusTone } from "@/components/ui";
import { listOf, useProperties } from "@/lib/owner";
import { color, onBrandBlack, radius, space } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type R = { id: string; full_name: string; phone: string; room_number?: string; bed_number?: string; status: string; kyc_status?: string; portal_enabled?: boolean; kyc_days_left?: number | null };

export default function ResidentsTab() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const [status, setStatus] = useState("ACTIVE");
  const [q, setQ] = useState("");
  const list = useData<{ items: R[] }>(current ? `/residents?status=${status}&page_size=100&property_id=${current}` : null);
  const pending = useData<{ items: unknown[] }>(current ? `/residents/pending-approvals?property_id=${current}` : null);
  const reloadList = list.reload;
  const reloadPending = pending.reload;
  useFocusEffect(useCallback(() => { reloadProps(); reloadList(); reloadPending(); }, [reloadProps, reloadList, reloadPending]));

  const items = useMemo(() => {
    const all = listOf<R>(list.data as never);
    const t = q.trim().toLowerCase();
    return t ? all.filter((r) => r.full_name.toLowerCase().includes(t) || r.phone.includes(t) || (r.room_number ?? "").includes(t)) : all;
  }, [list.data, q]);
  const waiting = listOf(pending.data as never).length;

  const emptyState = q ? (
    <Empty
      icon={<Users size={36} color={color.ink} weight="light" />}
      title="No matches"
      body={`Nobody matched "${q.trim()}".`}
      action={<Button title="Clear search" variant="secondary" onPress={() => setQ("")} />}
    />
  ) : status === "ACTIVE" ? (
    <Empty
      icon={<Users size={36} color={color.ink} weight="light" />}
      title="No residents yet"
      body={currentProp ? `Add residents to ${currentProp.name} or share the join QR code.` : "Add your first resident or share the join QR code."}
      action={<Button title="Add resident" onPress={() => router.push(current ? { pathname: "/manage/add-resident", params: { property: current } } : "/manage/add-resident")} />}
    />
  ) : (
    <Empty
      icon={<Users size={36} color={color.ink} weight="light" />}
      title={status === "NOTICE_PERIOD" ? "No one on notice" : "No moved-out residents"}
      body={status === "NOTICE_PERIOD" ? "Residents who give notice to move out appear here." : "Checked-out residents and their records appear here."}
    />
  );

  return (
    <Screen onRefresh={() => { reloadProps(); list.reload(); pending.reload(); }} refreshing={list.refreshing}>
      <Header back={false} title="Residents" sub={currentProp ? `${currentProp.name} · ${items.length} ${items.length === 1 ? "person" : "people"}` : (items.length && !list.loading ? `${items.length} ${items.length === 1 ? "person" : "people"}${q ? " found" : ""}` : undefined)} action={current ? <SmallButton label="Add" icon={<Plus size={16} color={color.bg} weight="bold" />} onPress={() => router.push({ pathname: "/manage/add-resident", params: { property: current } })} /> : undefined} />
      {waiting ? (
        <Card tone="black" onPress={() => router.push("/manage/approvals")} style={{ flexDirection: "row", alignItems: "center", gap: space(3), marginBottom: space(4) }}>
          <UserCheck size={26} color={onBrandBlack} />
          <Body style={{ color: onBrandBlack, flex: 1 }}>{waiting} new {waiting === 1 ? "sign-up" : "sign-ups"} waiting for approval</Body>
        </Card>
      ) : null}
      {props.length > 1 ? <View style={{ marginBottom: space(3) }}><Segmented value={current ?? ""} onChange={setCurrent} options={props.map((p) => ({ value: p.id, label: p.name }))} /></View> : null}
      {current ? (
        <>
          <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), height: 50, marginBottom: space(3) }}>
            <MagnifyingGlass size={18} color={color.ink3} />
            <TextInput value={q} onChangeText={setQ} placeholder="Search name, phone or room" placeholderTextColor={color.ink3} style={{ flex: 1, fontSize: 16, color: color.ink }} />
            {q ? <Pressable onPress={() => setQ("")} hitSlop={10} accessibilityLabel="Clear search" style={{ width: 24, height: 24, borderRadius: 12, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}><X size={13} color={color.ink} weight="bold" /></Pressable> : null}
          </View>
          <Segmented value={status} onChange={setStatus} options={[{ value: "ACTIVE", label: "Living here" }, { value: "NOTICE_PERIOD", label: "On notice" }, { value: "CHECKED_OUT", label: "Moved out" }]} />
          <View style={{ height: space(3) }} />
        </>
      ) : null}
      {propsLoading || list.loading ? <LoadingCards /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to start adding and managing residents." />
      ) : list.error && !list.isEmptyError ? <ErrorBox message={list.error} onRetry={list.reload} /> : items.length ? (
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
      ) : emptyState}
    </Screen>
  );
}
