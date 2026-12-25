import { router, useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { Text, View } from "react-native";
import { Bed, Plus } from "phosphor-react-native";
import { PropertyPicker, Header, NoPropertyState, SmallButton } from "@/components/kit";
import { Reveal } from "@/components/motion";
import { Body, Button, Card, Empty, ErrorBox, LoadingCards, Screen, Segmented, tap } from "@/components/ui";
import { useWide } from "@/lib/layout";
import { useProperties } from "@/lib/owner";
import { roomTypeLabel } from "@/lib/rooms";
import { brandBlack, color, onBrandBlack, radius, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Room = { id: string; room_number: string; floor_number: number; room_type: string; base_rent: number; total_beds: number; occupied_beds: number; available_beds: number; is_active: boolean };
type Floor = { floor_number: number; rooms: Room[]; total_rooms: number; total_beds: number; occupied_beds: number; available_beds: number };
type Capacity = { total_capacity: number; used_beds: number; remaining_beds: number };
type HomeOverview = { homes: { id: string; residents: number }[] };

function BedDots({ total, occupied }: { total: number; occupied: number }) {
  return (
    <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 5 }}>
      {Array.from({ length: total }, (_, i) => (
        <View key={i} style={{ width: 14, height: 14, borderRadius: 4, backgroundColor: i < occupied ? color.accent : "transparent", borderWidth: 1.5, borderColor: i < occupied ? color.accent : color.ink3, borderStyle: i < occupied ? "solid" : "dashed" }} />
      ))}
    </View>
  );
}

export default function RoomsTab() {
  const wide = useWide();
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const currentProp = props.find((p) => p.id === current);
  const fw = useData<{ floors: Floor[] }>(current ? `/rooms/floor-wise?property_id=${current}` : null);
  const cap = useData<Capacity>("/company/bed-capacity");
  const ov = useData<HomeOverview>("/reports/homes");
  const reload = fw.reload;
  const reloadCap = cap.reload;
  const reloadOv = ov.reload;
  useFocusEffect(useCallback(() => { reloadProps(); reload(); reloadCap(); reloadOv(); }, [reloadProps, reload, reloadCap, reloadOv]));

  // Archived rooms (deleted with history) are kept for records but not shown on the floor plan.
  const floors = (fw.data?.floors ?? []).map((f) => ({ ...f, rooms: f.rooms.filter((r) => r.is_active) })).filter((f) => f.rooms.length)
    .map((f) => ({ ...f, total_beds: f.rooms.reduce((a, r) => a + r.total_beds, 0), occupied_beds: f.rooms.reduce((a, r) => a + r.occupied_beds, 0), available_beds: f.rooms.reduce((a, r) => a + r.available_beds, 0) }));
  const [filter, setFilter] = useState<"all" | "free" | "full">("all");
  const shown = floors.map((f) => ({ ...f, rooms: f.rooms.filter((r) => filter === "all" || (filter === "free" ? r.available_beds > 0 : r.available_beds === 0)) })).filter((f) => f.rooms.length);
  const totals = floors.reduce((a, f) => ({ beds: a.beds + f.total_beds, occ: a.occ + f.occupied_beds }), { beds: 0, occ: 0 });
  const allRooms = floors.flatMap((f) => f.rooms);
  const totalRoomsCount = allRooms.length;
  const freeBedsCount = Math.max(0, totals.beds - totals.occ);
  const emptyRoomsCount = allRooms.filter((r) => r.occupied_beds === 0).length;
  const occupancyPct = totals.beds ? Math.round((totals.occ / totals.beds) * 100) : 0;
  const homeMatch = current ? ov.data?.homes?.find((h) => h.id === current) : undefined;
  const residentsCount = homeMatch ? homeMatch.residents : totals.occ;

  const statItems: { label: string; value: string | number; highlight?: string }[] = [
    { label: "Total Rooms", value: totalRoomsCount },
    { label: "Total Beds", value: totals.beds },
    { label: "Beds Filled", value: totals.occ },
    { label: "Beds Free", value: freeBedsCount, highlight: "#9fd9b8" },
    { label: "Empty Rooms", value: emptyRoomsCount },
    { label: "Occupancy", value: `${occupancyPct}%`, highlight: "#9fd9b8" },
    { label: "Residents", value: residentsCount },
  ];

  return (
    <Screen onRefresh={() => { fw.reload(); cap.reload(); ov.reload(); }} refreshing={fw.refreshing}>
      <Header back={false} title="Rooms" sub={props.length > 1 ? undefined : currentProp?.name}
        action={current ? <SmallButton label="Add room" icon={<Plus size={16} color={color.onAccent} weight="bold" />} onPress={() => router.push({ pathname: "/manage/room/new", params: { property: current } })} /> : undefined} />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {cap.data ? (
        <Card tone="cream" style={{ marginBottom: space(4) }}>
          <Body>Bed capacity on your plan: {cap.data.used_beds} of {cap.data.total_capacity} used ({cap.data.remaining_beds} left).</Body>
        </Card>
      ) : null}
      {current && floors.length ? (
        <View style={{ backgroundColor: brandBlack, borderRadius: radius.lg, padding: space(4), marginBottom: space(4), gap: space(3) }}>
          <View style={{ flexDirection: "row", flexWrap: "wrap", rowGap: space(3) }}>
            {statItems.map((st) => (
              <View key={st.label} style={{ width: wide ? "25%" : "33.33%", paddingRight: space(2) }}>
                <Text style={{ fontSize: 22, lineHeight: 28, fontWeight: "700", letterSpacing: -0.5, color: st.highlight ?? onBrandBlack, fontVariant: ["tabular-nums"] }} numberOfLines={1} adjustsFontSizeToFit>
                  {st.value}
                </Text>
                <Text style={[type.small, { color: "#ffffffb8" }]} numberOfLines={1}>{st.label}</Text>
              </View>
            ))}
          </View>
        </View>
      ) : null}
      {floors.length ? (
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: space(4) }}>
          <Segmented value={filter} onChange={setFilter} options={[{ value: "all", label: "All rooms" }, { value: "free", label: "Has free beds" }, { value: "full", label: "Full" }]} />
        </View>
      ) : null}
      {propsLoading || fw.loading ? <LoadingCards /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to set up floors, rooms, and beds." />
      ) : fw.error && !fw.isEmptyError ? <ErrorBox message={fw.error} onRetry={fw.reload} /> : floors.length && !shown.length ? (
        <Empty
          icon={<Bed size={36} color={color.ink} weight="light" />}
          title="No matching rooms"
          body="No rooms match the selected filter."
          action={<Button title="Show all rooms" variant="secondary" onPress={() => setFilter("all")} />}
        />
      ) : floors.length ? (
        shown.map((f) => {
          const emptyFloorRooms = f.rooms.filter((r) => r.occupied_beds === 0).length;
          return (
            <View key={f.floor_number} style={{ marginBottom: space(6) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "baseline", marginBottom: space(3) }}>
                <Text style={[type.h2, { color: color.ink }]}>{f.floor_number === 0 ? "Ground floor" : `Floor ${f.floor_number}`}</Text>
                <Text style={[type.small, { color: color.ink3 }]}>
                  {f.available_beds ? `${f.available_beds} ${f.available_beds === 1 ? "bed" : "beds"} free${emptyFloorRooms ? `, ${emptyFloorRooms} ${emptyFloorRooms === 1 ? "room" : "rooms"} empty` : ""}` : "All full"}
                </Text>
              </View>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(3) }}>
                {f.rooms.map((r, i) => (
                  <Reveal key={r.id} index={i} style={{ width: wide ? "18.9%" : "48%" }}>
                    <Card onPress={() => { tap(); router.push({ pathname: "/manage/room/[id]", params: { id: r.id } }); }}
                      style={{ padding: space(3.5), gap: space(2.5), opacity: r.is_active ? 1 : 0.5 }}>
                      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                        <Text style={{ fontSize: 18, lineHeight: 24, fontWeight: "700", letterSpacing: -0.3, color: color.ink }}>{r.room_number}</Text>
                        <Text style={[type.small, { fontWeight: "600", color: r.available_beds ? color.ok : color.ink3 }]}>{r.available_beds ? `${r.available_beds} free` : "Full"}</Text>
                      </View>
                      <BedDots total={r.total_beds} occupied={r.occupied_beds} />
                      <Body muted style={{ fontSize: 13 }}>{roomTypeLabel(r.room_type)}</Body>
                    </Card>
                  </Reveal>
                ))}
              </View>
            </View>
          );
        })
      ) : (
        <Empty
          icon={<Bed size={36} color={color.ink} weight="light" />}
          title="No rooms yet"
          body="Add your first room. Its beds are created automatically."
          action={<Button title="Add room" onPress={() => router.push({ pathname: "/manage/room/new", params: { property: current } })} />}
        />
      )}
    </Screen>
  );
}
