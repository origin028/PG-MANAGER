import { router, useFocusEffect } from "expo-router";
import { useCallback, useEffect, useState } from "react";
import { Platform, Pressable, Text, TextInput, View } from "react-native";
import { CaretRight, MagnifyingGlass, Plus, UserCheck, Users, X } from "@/components/icons";
import { Reveal } from "@/components/motion";
import { Divider, Header, NoPropertyState, PropertyPicker, SmallButton } from "@/components/kit";
import { Badge, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, statusTone } from "@/components/ui";
import { fmtDateDMY } from "@/lib/dates";
import { fx } from "@/lib/fx";
import { useStacked, useWide } from "@/lib/layout";
import { listOf, useProperties } from "@/lib/owner";
import { color, radius, space, type } from "@/lib/theme";
import { useData, usePaged } from "@/lib/use-data";

type R = {
  id: string;
  full_name: string;
  room_number?: string;
  check_in_date?: string | null;
  status: string;
};

type CountRes = { total?: number; items?: unknown[] };

const STATUS_LABEL: Record<string, string> = {
  ACTIVE: "Living",
  NOTICE_PERIOD: "On Notice",
  CHECKED_OUT: "Moved Out",
};

const statusLabel = (st?: string) => STATUS_LABEL[(st ?? "").toUpperCase()] ?? (st || "-");

export default function ResidentsTab() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const [status, setStatus] = useState("ACTIVE");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => { const t = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(t); }, [q]);
  const wide = useWide();
  const stacked = useStacked();

  const qParam = search ? `&q=${encodeURIComponent(search)}` : "";
  const list = usePaged<R>(current ? `/residents?status=${status}&property_id=${current}&page=1&page_size=50${qParam}` : null);
  const activeCountRes = useData<CountRes>(current ? `/residents?status=ACTIVE&property_id=${current}&page=1&page_size=1${qParam}` : null);
  const noticeCountRes = useData<CountRes>(current ? `/residents?status=NOTICE_PERIOD&property_id=${current}&page=1&page_size=1${qParam}` : null);
  const outCountRes = useData<CountRes>(current ? `/residents?status=CHECKED_OUT&property_id=${current}&page=1&page_size=1${qParam}` : null);
  const pending = useData<{ items: unknown[] }>(current ? `/residents/pending-approvals?property_id=${current}` : null);

  const reloadList = list.reload;
  const reloadPending = pending.reload;
  const rActive = activeCountRes.reload;
  const rNotice = noticeCountRes.reload;
  const rOut = outCountRes.reload;
  useFocusEffect(
    useCallback(() => {
      reloadProps();
      reloadList();
      reloadPending();
      rActive();
      rNotice();
      rOut();
    }, [reloadProps, reloadList, reloadPending, rActive, rNotice, rOut]),
  );

  const countOf = (d: CountRes | null | undefined, fallback?: number) =>
    typeof d?.total === "number" ? d.total : fallback;

  const trimmedQ = q.trim().toLowerCase();
  const items = trimmedQ && trimmedQ !== search.toLowerCase()
    ? list.items.filter(
        (r) =>
          (r.full_name ?? "").toLowerCase().includes(trimmedQ) ||
          (r.room_number ?? "").toLowerCase().includes(trimmedQ),
      )
    : list.items;

  const waiting = listOf(pending.data as never).length;
  const displayCount = !list.loading ? list.total : undefined;
  const activeCount = countOf(activeCountRes.data, status === "ACTIVE" ? displayCount : undefined);
  const noticeCount = countOf(noticeCountRes.data, status === "NOTICE_PERIOD" ? displayCount : undefined);
  const outCount = countOf(outCountRes.data, status === "CHECKED_OUT" ? displayCount : undefined);

  const tabLabel = (base: string, n?: number) => (typeof n === "number" ? `${base} (${n})` : base);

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
    <Screen
      onRefresh={() => {
        reloadProps();
        list.reload();
        pending.reload();
        rActive();
        rNotice();
        rOut();
      }}
      refreshing={list.refreshing}
    >
      <Header
        back={false}
        title={typeof displayCount === "number" ? `Residents (${displayCount})` : "Residents"}
        action={current ? <SmallButton label="Add" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => router.push({ pathname: "/manage/add-resident", params: { property: current } })} /> : undefined}
      />

      {/* Select PG immediately after Residents heading; opens a side Drawer instead of a popup */}
      <PropertyPicker props={props} value={current} onChange={setCurrent} variant="drawer" alwaysShow placeholder="Select PG" />

      {waiting ? (
        <Card onPress={() => router.push("/manage/approvals")} style={{ flexDirection: "row", alignItems: "center", gap: space(3), marginBottom: space(4), borderColor: color.accent, paddingVertical: space(3) }}>
          <UserCheck size={22} color={color.accent} />
          <Text style={[type.label, { color: color.ink, flex: 1 }]}>{waiting} new {waiting === 1 ? "sign-up" : "sign-ups"} waiting for approval</Text>
          <CaretRight size={16} color={color.ink3} />
        </Card>
      ) : null}

      {current ? (
        <>
          <View style={{ flexDirection: "row", alignItems: "center", gap: space(2), backgroundColor: color.card, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, paddingHorizontal: space(4), minHeight: 46, marginBottom: space(3), maxWidth: wide ? 420 : undefined }}>
            <MagnifyingGlass size={18} color={color.ink3} />
            <TextInput
              value={q}
              onChangeText={setQ}
              placeholder="Search by name or room number"
              placeholderTextColor={color.ink3}
              accessibilityLabel="Search residents"
              style={{ flex: 1, height: "100%", fontSize: 16, color: color.ink, ...(Platform.OS === "web" ? ({ outlineStyle: "none" } as object) : null) }}
            />
            {q ? (
              <Pressable onPress={() => setQ("")} hitSlop={10} accessibilityLabel="Clear search" style={{ width: 24, height: 24, borderRadius: 12, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
                <X size={13} color={color.ink} weight="bold" />
              </Pressable>
            ) : null}
          </View>
          <Segmented
            value={status}
            onChange={setStatus}
            options={[
              { value: "ACTIVE", label: tabLabel("Living", activeCount) },
              { value: "NOTICE_PERIOD", label: tabLabel("On Notice", noticeCount) },
              { value: "CHECKED_OUT", label: tabLabel("Moved Out", outCount) },
            ]}
          />
          <View style={{ height: space(3) }} />
        </>
      ) : null}

      {propsLoading || list.loading ? <LoadingCards /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to start adding and managing residents." />
      ) : list.error && !list.isEmptyError ? <ErrorBox message={list.error} onRetry={list.reload} /> : items.length ? (
        <Card style={{ paddingVertical: space(1), paddingHorizontal: space(wide ? 3 : 2.5) }}>
          {/* Column headers. Large text or a very narrow window stacks each row instead (below). */}
          {stacked ? null : <View style={{ flexDirection: "row", alignItems: "center", paddingVertical: space(2.5), gap: space(wide ? 2 : 1.5), borderBottomWidth: 1, borderBottomColor: color.line }}>
            <Text style={[type.small, { flex: 1, color: color.ink3, fontWeight: "700", fontSize: wide ? 13 : 11.5 }]} numberOfLines={1}>Name</Text>
            <Text style={[type.small, { width: wide ? 110 : 40, color: color.ink3, fontWeight: "700", textAlign: "center", fontSize: wide ? 13 : 11.5 }]} numberOfLines={1}>Room</Text>
            <Text style={[type.small, { width: wide ? 130 : 76, color: color.ink3, fontWeight: "700", textAlign: "center", fontSize: wide ? 13 : 11.5 }]} numberOfLines={1} adjustsFontSizeToFit>Joining Date</Text>
            <Text style={[type.small, { width: wide ? 110 : 82, color: color.ink3, fontWeight: "700", textAlign: "right", fontSize: wide ? 13 : 11.5 }]} numberOfLines={1}>Status</Text>
          </View>}
          {items.map((r, i) => (
            <Reveal key={r.id} index={i} from={8}>
              {i ? <Divider /> : null}
              <Pressable
                {...fx("row")}
                accessibilityRole="button"
                accessibilityLabel={`Open ${r.full_name}`}
                onPress={() => router.push({ pathname: "/manage/resident/[id]", params: { id: r.id } })}
                style={{ flexDirection: "row", alignItems: "center", gap: space(wide ? 2 : 1.5), minHeight: 54, paddingVertical: space(2), borderRadius: radius.sm }}
              >
                {stacked ? (
                  <View style={{ flex: 1, gap: space(1) }}>
                    <Text style={[type.label, { color: color.ink, fontSize: 13.5 }]} numberOfLines={2}>{r.full_name}</Text>
                    <Text style={[type.small, { color: color.ink2, fontVariant: ["tabular-nums"] }]}>
                      Room {r.room_number || "-"} · Joined {fmtDateDMY(r.check_in_date)}
                    </Text>
                    <View style={{ alignSelf: "flex-start" }}>
                      <Badge label={statusLabel(r.status)} tone={statusTone(r.status)} />
                    </View>
                  </View>
                ) : <>
                <Text style={[type.label, { flex: 1, color: color.ink, fontSize: wide ? 14 : 13.5 }]} numberOfLines={1}>{r.full_name}</Text>
                <Text style={[type.small, { width: wide ? 110 : 40, color: color.ink2, textAlign: "center", fontSize: wide ? 13 : 12, fontVariant: ["tabular-nums"] }]} numberOfLines={1}>
                  {r.room_number || "-"}
                </Text>
                <Text style={[type.small, { width: wide ? 130 : 76, color: color.ink2, textAlign: "center", fontSize: wide ? 13 : 11.5, fontVariant: ["tabular-nums"] }]} numberOfLines={1} adjustsFontSizeToFit>
                  {fmtDateDMY(r.check_in_date)}
                </Text>
                <View style={{ width: wide ? 110 : 82, alignItems: "flex-end" }}>
                  <View>
                    <Badge label={statusLabel(r.status)} tone={statusTone(r.status)} />
                  </View>
                </View>
                </>}
              </Pressable>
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
