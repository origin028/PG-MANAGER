import { View } from "react-native";
import { Body, ErrorBox, Segmented, Skeleton } from "@/components/ui";
import { useData } from "@/lib/use-data";

export type FreeBed = { id: string; room_id: string; room_number?: string; bed_number: string; monthly_rent?: number };

/** Chips of free beds in a home. Calls back with the chosen bed (and its suggested rent). */
export function BedPicker({ propertyId, value, onChange }: { propertyId?: string | null; value: string; onChange: (bed: FreeBed) => void }) {
  const { data, error, loading, reload } = useData<FreeBed[]>(propertyId ? `/beds?property_id=${propertyId}&status=AVAILABLE` : null);
  const beds = Array.isArray(data) ? data : [];
  if (!propertyId) return <Body muted>Select a property first.</Body>;
  if (loading) return <Skeleton h={40} />;
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!beds.length) return <Body muted>No free beds. Add beds in Rooms first.</Body>;
  return (
    <View>
      <Segmented value={value} onChange={(id) => { const b = beds.find((x) => x.id === id); if (b) onChange(b); }}
        options={beds.map((b) => ({ value: b.id, label: `Room ${b.room_number ?? "?"}, bed ${b.bed_number}` }))} />
    </View>
  );
}
