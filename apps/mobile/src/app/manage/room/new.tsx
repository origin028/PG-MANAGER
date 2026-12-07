import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Text, View } from "react-native";
import { Header, NoPropertyState, digits } from "@/components/kit";
import { toast } from "@/components/motion";
import { Body, Button, Card, ErrorBox, Field, LoadingCards, Screen, Segmented } from "@/components/ui";
import { api } from "@/lib/api";
import { useProperties } from "@/lib/owner";
import { ROOM_TYPES } from "@/lib/rooms";
import { color, space, type } from "@/lib/theme";

/** New room: choosing the sharing type creates that many beds, each at the room's rent. */
export default function NewRoom() {
  const { property } = useLocalSearchParams<{ property?: string | string[] }>();
  const paramProp = (Array.isArray(property) ? property[0] : property)?.trim() ?? "";
  const { props, current, setCurrent, loading: propsLoading } = useProperties();
  const propertyId = paramProp || current || "";
  const selectedProp = props.find((p) => p.id === propertyId);

  const [f, setF] = useState({ room_number: "", floor_number: "1", room_type: "DOUBLE_SHARING", rent: "", deposit: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const beds = ROOM_TYPES.find((t) => t.value === f.room_type)?.beds ?? 2;

  async function save() {
    if (!propertyId) {
      setError("Select a PG property first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const room = await api<{ id?: string }>("/rooms", {
        method: "POST",
        json: {
          property_id: propertyId,
          room_number: f.room_number.trim(),
          floor_number: Number(f.floor_number || 0),
          room_type: f.room_type,
          base_monthly_rent: Number(f.rent),
          deposit_amount: Number(f.deposit || 0),
          auto_create_beds: true,
          bed_count: beds,
        },
      });
      if (!room?.id) throw new Error("Room was created, but the server did not return its ID.");
      toast("Room created");
      router.replace({ pathname: "/manage/room/[id]", params: { id: room.id } });
    } catch (e) {
      setError((e as Error).message || "Could not create room.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Header title="Add room" sub={selectedProp?.name} />
      {propsLoading && !paramProp ? (
        <LoadingCards n={2} />
      ) : !propertyId ? (
        <NoPropertyState title="No PG selected" body="Add a PG property first before creating rooms." />
      ) : (
        <>
          {!paramProp && props.length > 1 ? (
            <View style={{ marginBottom: space(4) }}>
              <Segmented
                value={propertyId}
                onChange={(v) => {
                  setCurrent(v);
                  setError(null);
                }}
                options={props.map((p) => ({ value: p.id, label: p.name }))}
              />
            </View>
          ) : null}
          <Card>
            <Field label="Room number" value={f.room_number} onChangeText={(t) => { setError(null); setF({ ...f, room_number: t }); }} maxLength={50} placeholder="203" />
            <Field label="Floor" value={f.floor_number} onChangeText={(t) => { setError(null); setF({ ...f, floor_number: digits(t) }); }} maxLength={3} keyboardType="number-pad" hint="0 for ground floor." />
            <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Sharing</Text>
            <Segmented value={f.room_type} onChange={(v) => setF({ ...f, room_type: v })} options={ROOM_TYPES.map((t) => ({ value: t.value, label: t.label }))} />
            <View style={{ height: space(4) }} />
            <Field label="Rent per bed (₹ / month)" value={f.rent} onChangeText={(t) => { setError(null); setF({ ...f, rent: digits(t) }); }} keyboardType="number-pad" />
            <Field label="Deposit per bed (₹)" value={f.deposit} onChangeText={(t) => { setError(null); setF({ ...f, deposit: digits(t) }); }} keyboardType="number-pad" />
            <Body muted>{beds} {beds === 1 ? "bed" : "beds"} will be created. You can add or remove beds later.</Body>
          </Card>
          {error ? <View style={{ marginTop: space(3) }}><ErrorBox message={error} /></View> : null}
          <Button title="Create room" onPress={save} loading={busy} disabled={!propertyId || !f.room_number.trim() || Number(f.rent) <= 0} style={{ marginTop: space(5) }} />
        </>
      )}
    </Screen>
  );
}
