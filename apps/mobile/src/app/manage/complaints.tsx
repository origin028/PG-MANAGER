import { useFocusEffect } from "expo-router";
import { useCallback, useState } from "react";
import { Text, View } from "react-native";
import { Wrench } from "phosphor-react-native";
import { Badge, Body, Button, Card, Empty, ErrorBox, Field, LoadingCards, Screen, Segmented, pretty, statusTone, Choice } from "@/components/ui";
import { ComplaintPhoto } from "@/components/complaint-photo";
import { Header, SmallButton } from "@/components/kit";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/dates";
import { color, space, type } from "@/lib/theme";
import { useData, usePaged } from "@/lib/use-data";

const QUICK_REPLIES = ["Done", "Need some time"];

type StaffM = { id: string; name: string; role: string; is_active: boolean };
type Complaint = { photo_path?: string | null; assigned_staff_name?: string; id: string; title: string; description?: string; category: string; status: string; priority?: string; created_at: string; resident_name?: string; room_number?: string };
const OPEN = ["OPEN", "IN_PROGRESS", "ASSIGNED", "PENDING"];

export default function Issues() {
  const [tab, setTab] = useState<"open" | "done">("open");
  // state=open is every open complaint, never a page of them. Older servers ignore it, so the list is filtered here too.
  const { items: all, error, isEmptyError, loading, refreshing, reload, hasMore, loadMore, loadingMore, moreError } =
    usePaged<Complaint>(`/complaints?state=${tab}&page_size=100&paged=true`);
  useFocusEffect(useCallback(() => { reload(); }, [reload]));
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const staff = useData<StaffM[]>("/staff");
  const [assigning, setAssigning] = useState<string | null>(null);

  async function assign(c: Complaint, staffId: string) {
    setBusy(true); setErr(null);
    try { await api(`/complaints/${c.id}/assign`, { method: "POST", json: { assigned_staff_id: staffId } }); setAssigning(null); reload(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  const shown = all.filter((c) => (tab === "open") === OPEN.includes((c.status ?? "").toUpperCase()));

  async function resolve(c: Complaint) {
    setBusy(true); setErr(null);
    try {
      await api(`/complaints/${c.id}/resolve`, { method: "POST", json: { resolution_notes: note.trim(), status: "RESOLVED" } });
      setOpen(null); setNote(""); reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <Screen onRefresh={reload} refreshing={refreshing}>
      <Header title="Complaints" sub="Issues residents raised in the app." />
      <Segmented value={tab} onChange={setTab} options={[{ value: "open", label: "Open" }, { value: "done", label: "Resolved" }]} />
      <View style={{ height: space(4) }} />
      {loading ? <LoadingCards n={2} /> : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : shown.length ? (
        <View style={{ gap: space(3) }}>
          {shown.map((c) => (
            <Card key={c.id} style={{ gap: space(2) }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", gap: space(3) }}>
                <Text style={[type.label, { color: color.ink, fontSize: 16, flex: 1 }]}>{c.title}</Text>
                <Badge label={pretty(c.status)} tone={statusTone(c.status)} />
              </View>
              {c.description && c.description !== c.title ? <Body>{c.description}</Body> : null}
              {c.photo_path ? <ComplaintPhoto complaintId={c.id} auto={tab === "open"} /> : null}
              <Body muted>{[pretty(c.category), c.resident_name, c.room_number ? `Room ${c.room_number}` : null, fmtDate(c.created_at)].filter(Boolean).join(", ")}</Body>
              {c.assigned_staff_name ? <Body>Assigned to {c.assigned_staff_name}</Body> : null}
              {tab === "open" && assigning === c.id ? (
                staff.loading ? <Body muted>Loading staff...</Body> : staff.error && !staff.isEmptyError ? <ErrorBox message={staff.error} onRetry={staff.reload} /> : (staff.data ?? []).filter((s) => s.is_active).length ? (
                  <Segmented value="" onChange={(v) => assign(c, v)} options={(staff.data ?? []).filter((s) => s.is_active).map((s) => ({ value: s.id, label: `${s.name} (${pretty(s.role).toLowerCase()})` }))} />
                ) : <Body muted>Add staff in More › Staff first.</Body>
              ) : null}
              {assigning === c.id && err ? <ErrorBox message={err} /> : null}
              {tab === "open" && assigning !== c.id && open !== c.id ? (
                <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2), marginTop: space(1) }}>
                  <SmallButton label="Resolve" onPress={() => { setOpen(c.id); setNote(""); setErr(null); }} />
                  <SmallButton label={c.assigned_staff_name ? "Reassign" : "Assign to staff"} tone="light" onPress={() => { setAssigning(c.id); setErr(null); }} />
                </View>
              ) : null}
              {tab === "open" ? (open === c.id ? (
                <>
                  <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2), marginBottom: space(2) }}>
                    {QUICK_REPLIES.map((q) => (
                      <Choice key={q} label={q} on={note === q} onPress={() => setNote(q)} />
                    ))}
                  </View>
                  <Field label="What was done?" value={note} onChangeText={setNote} placeholder="Tap replaced" />
                  {err ? <ErrorBox message={err} /> : null}
                  <Button title="Mark resolved" onPress={() => resolve(c)} loading={busy} disabled={note.trim().length < 3} />
                </>
              ) : null) : null}
            </Card>
          ))}
          {moreError ? <ErrorBox message={moreError} onRetry={loadMore} /> : null}
          {hasMore ? <Button title="Show older" variant="secondary" onPress={loadMore} loading={loadingMore} /> : null}
        </View>
      ) : <Empty icon={<Wrench size={44} color={color.ink} weight="light" />} title={tab === "open" ? "No open issues" : "Nothing resolved yet"} />}
    </Screen>
  );
}
