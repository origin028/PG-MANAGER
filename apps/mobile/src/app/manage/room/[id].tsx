import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { Bed, Trash } from "phosphor-react-native";
import { Header, ListRow, confirmAction, digits } from "@/components/kit";
import { toast } from "@/components/motion";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, H2, LoadingCards, Screen, Segmented, pretty } from "@/components/ui";
import { api } from "@/lib/api";
import { ROOM_TYPES, roomTypeLabel } from "@/lib/rooms";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type BedS = {
  id: string;
  bed_number: string;
  status: string;
  monthly_rent?: number | null;
  is_active?: boolean;
  resident_id?: string | null;
  resident_name?: string | null;
};

type RoomD = {
  id: string;
  property_id: string;
  room_number: string;
  floor_number: number;
  room_type: string;
  base_monthly_rent?: number;
  base_rent?: number;
  deposit_amount?: number;
  is_active: boolean;
  beds?: BedS[];
};

export default function RoomDetail() {
  const { id } = useLocalSearchParams<{ id?: string | string[] }>();
  const roomId = (Array.isArray(id) ? id[0] : id)?.trim() ?? "";

  const room = useData<RoomD>(roomId ? `/rooms/${roomId}` : null);
  const beds = useData<BedS[]>(roomId ? `/beds/rooms/${roomId}/beds` : null);
  const [panel, setPanel] = useState<null | "edit" | "add">(null);
  const [f, setF] = useState({ room_number: "", floor_number: "", room_type: "" });
  const [addCount, setAddCount] = useState("1");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = () => {
    if (!roomId) return;
    room.reload();
    beds.reload();
  };

  const r = room.data;
  const rent = r?.base_monthly_rent ?? r?.base_rent ?? 0;

  // Merge authoritative resident allocation from RoomRead.beds (`resident_id`, `resident_name`)
  // with `/beds/rooms/:id/beds` so cross-property room/bed numbers never collide.
  const roomBedsById = new Map((r?.beds ?? []).map((b) => [b.id, b]));
  const rawBeds = beds.data?.length ? beds.data : r?.beds ?? [];
  const list: BedS[] = rawBeds.map((b) => {
    const detailed = roomBedsById.get(b.id);
    return detailed ? { ...b, resident_id: detailed.resident_id ?? b.resident_id, resident_name: detailed.resident_name ?? b.resident_name, status: detailed.resident_id ? "OCCUPIED" : b.status } : b;
  });

  async function run(fn: () => Promise<unknown>, successMsg?: string) {
    if (!roomId) return;
    setBusy(true);
    setError(null);
    try {
      await fn();
      setPanel(null);
      if (successMsg) toast(successMsg);
      reload();
    } catch (e) {
      setError((e as Error).message || "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  const openEdit = () => {
    if (!r || !r.is_active) return;
    setError(null);
    setF({ room_number: r.room_number, floor_number: String(r.floor_number), room_type: r.room_type });
    setPanel(panel === "edit" ? null : "edit");
  };

  const openAdd = () => {
    if (!r || !r.is_active) return;
    setError(null);
    setPanel(panel === "add" ? null : "add");
  };

  const saveRoom = () =>
    run(
      () =>
        api(`/rooms/${roomId}`, {
          method: "PATCH",
          json: {
            room_number: f.room_number.trim(),
            floor_number: Number(f.floor_number || 0),
            room_type: f.room_type,
          },
        }),
      "Room updated",
    );

  const addBeds = () =>
    run(async () => {
      await api(`/rooms/${roomId}`, { method: "PATCH", json: { add_beds: Number(addCount) } });
      setAddCount("1");
    }, "Beds added");

  const removeBed = (b: BedS) =>
    confirmAction(`Remove bed ${b.bed_number}?`, "This bed will no longer be available for residents.", "Remove", () =>
      run(() => api(`/beds/${b.id}`, { method: "DELETE" }), `Bed ${b.bed_number} removed`),
    );

  const deleteRoom = () =>
    confirmAction(
      `Delete room ${r?.room_number ?? ""}?`,
      "Only possible when nobody lives in it. Rooms with past residents are archived instead.",
      "Delete",
      async () => {
        if (!roomId) return;
        setBusy(true);
        setError(null);
        try {
          const res = await api<{ status?: string }>(`/rooms/${roomId}`, { method: "DELETE" });
          toast(res?.status === "DEACTIVATED" ? "Room archived" : "Room deleted");
          if (router.canGoBack()) router.back();
          else router.replace("/owner/rooms");
        } catch (e) {
          setError((e as Error).message || "Could not delete room.");
        } finally {
          setBusy(false);
        }
      },
    );

  return (
    <Screen onRefresh={reload} refreshing={room.refreshing || beds.refreshing}>
      <Header
        title={r ? `Room ${r.room_number}` : "Room"}
        sub={r ? `${r.floor_number === 0 ? "Ground floor" : `Floor ${r.floor_number}`}, ${roomTypeLabel(r.room_type).toLowerCase()}, ${rupees(rent)} per bed` : undefined}
        action={r && !r.is_active ? <Badge label="Archived" /> : undefined}
      />

      {error ? <View style={{ marginBottom: space(3) }}><ErrorBox message={error} /></View> : null}

      {!roomId ? (
        <Empty
          icon={<Bed size={36} color={color.ink} weight="light" />}
          title="Invalid room"
          body="No room ID was provided."
          action={<Button title="Back to rooms" onPress={() => router.replace("/owner/rooms")} />}
        />
      ) : room.loading && !r ? (
        <LoadingCards />
      ) : room.error && !r ? (
        <ErrorBox message={room.error} onRetry={reload} />
      ) : !r ? (
        <Empty
          icon={<Bed size={36} color={color.ink} weight="light" />}
          title="Room not found"
          body="This room could not be loaded or may have been deleted."
          action={<Button title="Back to rooms" onPress={() => router.replace("/owner/rooms")} />}
        />
      ) : (
        <>
          {!r.is_active ? (
            <Card tone="cream" style={{ marginBottom: space(3) }}>
              <Body>This room is archived to preserve past resident records and cannot be edited.</Body>
            </Card>
          ) : (
            <View style={{ flexDirection: "row", gap: space(2) }}>
              <Button title="Edit room" variant="secondary" onPress={openEdit} disabled={busy} style={{ flex: 1 }} />
              <Button title="Add beds" variant="secondary" onPress={openAdd} disabled={busy} style={{ flex: 1 }} />
            </View>
          )}

          {panel === "edit" && r.is_active ? (
            <Card style={{ marginTop: space(3) }}>
              <Field label="Room number" value={f.room_number} onChangeText={(t) => setF({ ...f, room_number: t })} maxLength={50} />
              <Field label="Floor" value={f.floor_number} onChangeText={(t) => setF({ ...f, floor_number: digits(t) })} maxLength={3} keyboardType="number-pad" hint="0 for ground floor." />
              <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Sharing</Text>
              <Segmented value={f.room_type} onChange={(v) => setF({ ...f, room_type: v })} options={ROOM_TYPES.map((t) => ({ value: t.value, label: t.label }))} />
              <View style={{ height: space(4) }} />
              {/* Rent/deposit per bed are no longer edited here; set per-resident instead. */}
              <Button title="Save room" onPress={saveRoom} loading={busy} disabled={busy || !f.room_number.trim()} />
            </Card>
          ) : null}

          {panel === "add" && r.is_active ? (
            <Card style={{ marginTop: space(3) }}>
              <Field label="How many beds to add?" value={addCount} onChangeText={(t) => setAddCount(digits(t).slice(0, 1))} keyboardType="number-pad" hint="Each new bed gets this room's rent." />
              <Button title={`Add ${addCount || 0} ${Number(addCount) === 1 ? "bed" : "beds"}`} onPress={addBeds} loading={busy} disabled={busy || Number(addCount) < 1} />
            </Card>
          ) : null}

          <H2>Beds</H2>
          {beds.loading && !list.length ? (
            <LoadingCards n={2} />
          ) : beds.error && !beds.isEmptyError && !list.length ? (
            <ErrorBox message={beds.error} onRetry={beds.reload} />
          ) : list.length ? (
            <Card style={{ paddingVertical: space(1) }}>
              {list.map((b) => {
                const residentId = b.resident_id ?? undefined;
                const residentName = b.resident_name ?? undefined;
                const statusUpper = (b.status ?? "AVAILABLE").toUpperCase();
                const isOccupied = Boolean(residentId) || statusUpper === "OCCUPIED";
                const sub = residentName
                  ? residentName
                  : statusUpper === "AVAILABLE"
                  ? `Free, ${rupees(b.monthly_rent ?? rent)}`
                  : pretty(statusUpper);
                return (
                  <ListRow
                    key={b.id}
                    leading={<Bed size={24} color={color.ink} weight={isOccupied ? "fill" : "light"} />}
                    title={`Bed ${b.bed_number}`}
                    sub={sub}
                    onPress={residentId ? () => router.push({ pathname: "/manage/resident/[id]", params: { id: residentId } }) : undefined}
                    right={
                      r.is_active && !isOccupied ? (
                        <Pressable
                          onPress={() => removeBed(b)}
                          disabled={busy}
                          hitSlop={10}
                          accessibilityRole="button"
                          accessibilityLabel={`Remove bed ${b.bed_number}`}
                          style={({ pressed }) => ({ padding: space(2), opacity: busy ? 0.4 : pressed ? 0.6 : 1 })}
                        >
                          <Trash size={20} color={color.bad} />
                        </Pressable>
                      ) : b.is_active === false ? (
                        <Badge label="Inactive" />
                      ) : undefined
                    }
                  />
                );
              })}
            </Card>
          ) : (
            <Body muted>No beds in this room.</Body>
          )}

          {r.is_active ? (
            <Button title="Delete room" variant="danger" onPress={deleteRoom} loading={busy && panel === null} disabled={busy} style={{ marginTop: space(8) }} />
          ) : null}
        </>
      )}
    </Screen>
  );
}
