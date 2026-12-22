import { router, useFocusEffect } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { Platform, Pressable, Text, TextInput, View } from "react-native";
import { CaretRight, MagnifyingGlass, Phone, Plus, UserCheck, Users, X } from "phosphor-react-native";
import { Reveal } from "@/components/motion";
import { Divider, Header, Initials, NoPropertyState, PropertyPicker, SmallButton, nice } from "@/components/kit";
import { Badge, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, statusTone } from "@/components/ui";
import { fx } from "@/lib/fx";
import { useWide } from "@/lib/layout";
import { listOf, useProperties } from "@/lib/owner";
import { callPhone, telUrl } from "@/lib/phone";
import { color, radius, space, type } from "@/lib/theme";
import { useData, usePaged } from "@/lib/use-data";

type R = { id: string; full_name: string; phone: string; room_number?: string; bed_number?: string; status: string; kyc_status?: string; portal_enabled?: boolean; kyc_days_left?: number | null };

/** Bed numbers often repeat the room ("103-A"); show just the bed part. */
const bedName = (r: R) => (r.bed_number ?? "").replace(`${r.room_number}-`, "") || "-";
const kycBadge = (r: R) =>
  r.portal_enabled === false ? <Badge label="Access paused" tone="bad" />
    : r.kyc_status === "SUBMITTED" ? <Badge label="KYC to check" tone="warn" />
    : r.kyc_status && r.kyc_status !== "VERIFIED" ? <Badge label={r.kyc_days_left != null ? `KYC ${r.kyc_days_left}d left` : `KYC ${nice(r.kyc_status).toLowerCase()}`} tone={r.kyc_days_left != null && r.kyc_days_left <= 2 ? "bad" : statusTone(r.kyc_status)} />
    : null;

export default function ResidentsTab() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const [status, setStatus] = useState("ACTIVE");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => { const t = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(t); }, [q]);
  const wide = useWide();
  // One page at a time, newest first; the search runs on the server, over everyone in the home.
  const list = usePaged<R>(current ? `/residents?status=${status}&property_id=${current}&page=1&page_size=50${search ? `&q=${encodeURIComponent(search)}` : ""}` : null);
  const pending = useData<{ items: unknown[] }>(current ? `/residents/pending-approvals?property_id=${current}` : null);
  const reloadList = list.reload;
  const reloadPending = pending.reload;
  useFocusEffect(useCallback(() => { reloadProps(); reloadList(); reloadPending(); }, [reloadProps, reloadList, reloadPending]));

  const items = list.items;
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
      <Header back={false} title="Residents" sub={!list.loading && list.total ? `${list.total} ${list.total === 1 ? "person" : "people"}` : undefined} action={current ? <SmallButton label="Add" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => router.push({ pathname: "/manage/add-resident", params: { property: current } })} /> : undefined} />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {waiting ? (
        <Card onPress={() => router.push("/manage/approvals")} style={{ flexDirection: "row", alignItems: "center", gap: space(3), marginBottom: space(4), borderColor: color.accent, paddingVertical: space(3) }}>
          <UserCheck size={22} color={color.accent} />
          <Text style={[type.label, { color: color.ink, flex: 1 }]}>{waiting} new {waiting === 1 ? "sign-up" : "sign-ups"} waiting for approval</Text>
          <CaretRight size={16} color={color.ink3} />
        </Card>
      ) : null}
      {current ? (
        <>
          <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), height: 46, marginBottom: space(3), maxWidth: wide ? 420 : undefined }}>
            <MagnifyingGlass size={18} color={color.ink3} />
            <TextInput value={q} onChangeText={setQ} placeholder="Search name, phone or room" placeholderTextColor={color.ink3} accessibilityLabel="Search residents" style={{ flex: 1, height: "100%", fontSize: 16, color: color.ink, ...(Platform.OS === "web" ? ({ outlineStyle: "none" } as object) : null) }} />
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
              {i ? <Divider /> : null}
              <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
              <Pressable {...fx("row")} accessibilityRole="button" accessibilityLabel={`Open ${r.full_name}`} onPress={() => router.push({ pathname: "/manage/resident/[id]", params: { id: r.id } })}
                style={{ flex: 1, flexDirection: "row", alignItems: "center", gap: space(3), minHeight: 60, marginLeft: -space(2), paddingHorizontal: space(2), borderRadius: radius.sm }}>
                <Initials name={r.full_name} size={36} />
                <View style={{ flex: wide ? 2 : 1 }}>
                  <Text style={[type.label, { color: color.ink, fontSize: 15 }]} numberOfLines={1}>{r.full_name}</Text>
                  {wide ? null : <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{r.room_number ? `Room ${r.room_number}, bed ${bedName(r)}` : "No bed yet"}</Text>}
                </View>
                {wide ? (
                  <>
                    <Text style={[type.body, { color: color.ink2, flex: 1.4 }]} numberOfLines={1}>{r.room_number ? `Room ${r.room_number}, bed ${bedName(r)}` : "No bed yet"}</Text>
                    <Text style={[type.body, { color: color.ink2, flex: 1, fontVariant: ["tabular-nums"] }]}>{r.phone}</Text>
                    <View style={{ width: 130, alignItems: "flex-start" }}>{kycBadge(r)}</View>
                  </>
                ) : <View style={{ justifyContent: "center" }}>{kycBadge(r)}</View>}
              </Pressable>
                {telUrl(r.phone) ? <Pressable onPress={() => callPhone(r.phone)} hitSlop={4} accessibilityRole="button" accessibilityLabel={`Call ${r.full_name}`}
                  style={({ pressed }) => ({ width: 38, height: 38, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, alignItems: "center", justifyContent: "center", opacity: pressed ? 0.6 : 1 })}>
                  <Phone size={17} color={color.ink2} />
                </Pressable> : null}
              </View>
            </Reveal>
          ))}
          {list.hasMore || list.moreError ? (
            <View style={{ paddingVertical: space(3), gap: space(2) }}>
              {list.moreError ? <ErrorBox message={list.moreError} onRetry={list.loadMore} /> : null}
              {list.hasMore ? <Button title={`Show more (${items.length} of ${list.total})`} variant="secondary" onPress={list.loadMore} loading={list.loadingMore} /> : null}
            </View>
          ) : null}
        </Card>
      ) : emptyState}
    </Screen>
  );
}
