import { File } from "expo-file-system";
import { router } from "expo-router";
import { useState } from "react";
import { Platform, Text, View } from "react-native";
import { DownloadSimple, FileArrowUp } from "phosphor-react-native";
import { PropertyPicker, Header, NoPropertyState, digits } from "@/components/kit";
import { toast } from "@/components/motion";
import { Badge, Body, Button, Card, ErrorBox, Field, LoadingCards, Screen, Segmented } from "@/components/ui";
import { api } from "@/lib/api";
import { downloadProtected } from "@/lib/download";
import { useProperties } from "@/lib/owner";
import { color, rupees, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Row = { row: number; status: "ok" | "error" | "already_imported"; errors: string[]; full_name?: string; phone?: string; room_number?: string; bed_number?: string; monthly_rent?: number };
type Check = { rows: Row[]; total: number; ok: number; error: number; already_imported: number; can_import: boolean };
type Done = Check & { imported: number; skipped: number; invites: number };

/** Browser: a hidden file input. Phone: the system file picker. Gives the file's text, or null if cancelled. */
async function pickCsv(): Promise<{ name: string; text: string } | null> {
  if (Platform.OS === "web") {
    return new Promise((resolve) => {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = ".csv,text/csv";
      input.onchange = async () => {
        const f = input.files?.[0];
        resolve(f ? { name: f.name, text: await f.text() } : null);
      };
      input.click();
    });
  }
  const res = await File.pickFileAsync({ mimeTypes: ["text/csv", "text/comma-separated-values", "text/plain", "application/vnd.ms-excel"] });
  if (res.canceled) return null;
  return { name: res.result.name, text: await res.result.text() };
}

/** Owner moves residents they already have onto the app from a spreadsheet, checked before anything is saved. */
export default function ImportResidents() {
  const { props, current, setCurrent, loading } = useProperties();
  const company = useData<{ kyc_deadline_days?: number }>("/settings/company");
  const usual = company.data?.kyc_deadline_days ?? 7;
  const [file, setFile] = useState<{ name: string; text: string } | null>(null);
  const [check, setCheck] = useState<Check | null>(null);
  const [kyc, setKyc] = useState<"usual" | "custom" | "none">("usual");
  const [days, setDays] = useState("");
  const [busy, setBusy] = useState<"check" | "import" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<Done | null>(null);

  async function runCheck(f: { name: string; text: string }) {
    if (!current) return;
    setBusy("check"); setError(null); setCheck(null); setDone(null);
    try { setCheck(await api<Check>("/residents/import/check", { method: "POST", json: { property_id: current, csv: f.text } })); }
    catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  }

  async function choose() {
    try {
      const f = await pickCsv();
      if (!f) return;
      setFile(f);
      await runCheck(f);
    } catch { setError("That file couldn't be opened. Save it as CSV and try again."); }
  }

  async function runImport() {
    if (!current || !file) return;
    setBusy("import"); setError(null);
    try {
      const n = Number(days);
      const res = await api<Done>("/residents/import", {
        method: "POST",
        json: { property_id: current, csv: file.text, no_kyc_deadline: kyc === "none", ...(kyc === "custom" ? { kyc_deadline_days: n } : {}) },
      });
      setDone(res); setCheck(null);
      toast(`${res.imported} residents added.`);
    } catch (e) {
      await runCheck(file); // shows which rows are left, and which were added before it stopped
      setError((e as Error).message);
    } finally { setBusy(null); }
  }

  if (!current) return (
    <Screen>
      <Header title="Import from spreadsheet" />
      {loading ? <LoadingCards n={2} /> : <NoPropertyState body="Add your first PG, then import its residents." />}
    </Screen>
  );

  const customOk = kyc !== "custom" || (Number(days) >= 1 && Number(days) <= 60);
  const problems = check?.rows.filter((r) => r.status === "error") ?? [];

  return (
    <Screen>
      <Header title="Import from spreadsheet" sub="Add the residents you already have, all at once." />
      <PropertyPicker props={props} value={current} onChange={(v) => { setCurrent(v); setFile(null); setCheck(null); setDone(null); }} />

      <Card style={{ gap: space(3) }}>
        <Text style={[type.label, { color: color.ink }]}>1. Fill in the template</Text>
        <Body muted style={{ fontSize: 14 }}>
          One resident per row, up to 300. Needed: full_name, phone, room_number, monthly_rent, check_in_date (like 25-03-2024).
          Optional: email, bed_number (empty picks a free bed in the room), security_deposit (what you hold now), rent_due_day (1 to 28, usually 5).
        </Body>
        <Button title="Download template" variant="secondary" icon={<DownloadSimple size={18} color={color.ink} />}
          onPress={() => downloadProtected(`/residents/import/template?property_id=${current}`, "residents_template.csv", "text/csv").catch((e) => toast((e as Error).message, "error"))} />
      </Card>

      <Card style={{ marginTop: space(3), gap: space(3) }}>
        <Text style={[type.label, { color: color.ink }]}>2. Choose the file</Text>
        <Body muted style={{ fontSize: 14 }}>Save it from Excel or Google Sheets as CSV. We check every row before saving anything.</Body>
        <Button title={file ? "Choose another file" : "Choose CSV file"} variant={file ? "secondary" : "primary"} loading={busy === "check"}
          icon={<FileArrowUp size={18} color={file ? color.ink : color.onAccent} />} onPress={choose} />
        {file ? <Body muted style={{ fontSize: 13 }}>{file.name}</Body> : null}
      </Card>

      {error ? <View style={{ marginTop: space(3) }}><ErrorBox message={error} /></View> : null}

      {check ? (
        <Card style={{ marginTop: space(3), gap: space(3) }}>
          <Text style={[type.label, { color: color.ink }]}>3. Check</Text>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: space(2) }}>
            <Badge label={`${check.ok} ready`} tone="ok" />
            {check.error ? <Badge label={`${check.error} with problems`} tone="bad" /> : null}
            {check.already_imported ? <Badge label={`${check.already_imported} already added`} /> : null}
          </View>
          {problems.length ? (
            <>
              <Body style={{ fontSize: 14 }}>Fix these rows in your spreadsheet, save, and choose the file again. Nothing is saved until every row is right.</Body>
              {problems.map((r) => (
                <View key={r.row} style={{ borderTopWidth: 1, borderTopColor: color.line, paddingTop: space(2), gap: 2 }}>
                  <Text style={[type.label, { color: color.ink }]}>Row {r.row}{r.full_name ? `: ${r.full_name}` : ""}</Text>
                  {r.errors.map((m, i) => <Text key={i} style={[type.small, { color: color.bad }]}>{m}</Text>)}
                </View>
              ))}
            </>
          ) : check.ok ? (
            check.rows.filter((r) => r.status === "ok").slice(0, 50).map((r) => (
              <Body key={r.row} muted style={{ fontSize: 13 }}>
                {r.full_name} · {digits(r.phone ?? "")} · Room {r.room_number} bed {r.bed_number} · {rupees(r.monthly_rent ?? 0)}
              </Body>
            ))
          ) : <Body muted style={{ fontSize: 14 }}>Everyone in this file has already been added.</Body>}
          {check.ok > 50 && !problems.length ? <Body muted style={{ fontSize: 13 }}>and {check.ok - 50} more.</Body> : null}
        </Card>
      ) : null}

      {check?.can_import ? (
        <Card style={{ marginTop: space(3), gap: space(3) }}>
          <Text style={[type.label, { color: color.ink }]}>4. KYC deadline</Text>
          <Body muted style={{ fontSize: 14 }}>How long these residents have to send their ID in the app before their access pauses.</Body>
          <Segmented value={kyc} onChange={setKyc} options={[
            { value: "usual", label: `${usual} days` }, { value: "custom", label: "Other" }, { value: "none", label: "No deadline" },
          ]} />
          {kyc === "custom" ? <Field label="Days (1 to 60)" value={days} onChangeText={(t) => setDays(digits(t).slice(0, 2))} keyboardType="number-pad" error={days && !customOk ? "Enter 1 to 60 days." : null} /> : null}
          {kyc === "none" ? <Body muted style={{ fontSize: 13 }}>For people whose ID you have already checked on paper. Their access never pauses for KYC.</Body> : null}
          <Body muted style={{ fontSize: 13 }}>Residents with an email get the same welcome email as when you add one by hand.</Body>
          <Button title={`Import ${check.ok} residents`} onPress={runImport} loading={busy === "import"} disabled={!customOk || !!busy} />
        </Card>
      ) : null}

      {done ? (
        <Card tone="cream" style={{ marginTop: space(3), gap: space(2) }}>
          <Text style={[type.label, { color: color.ink }]}>{done.imported} residents added</Text>
          {done.skipped ? <Body style={{ fontSize: 14 }}>{done.skipped} were already added before, so they were skipped.</Body> : null}
          {done.invites ? <Body style={{ fontSize: 14 }}>{done.invites} welcome emails are on their way.</Body> : null}
          <Button title="See residents" onPress={() => router.replace("/owner/residents")} />
        </Card>
      ) : null}
    </Screen>
  );
}
