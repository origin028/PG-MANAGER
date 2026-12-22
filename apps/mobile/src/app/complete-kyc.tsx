import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { ArrowLeft, CheckCircle, Clock } from "phosphor-react-native";
import { ConsentBox } from "@/components/consent";
import { POLICY_VERSION } from "@/lib/legal";
import { KycDocPicker, appendDocs, neededDocs, type Docs, type Method } from "@/components/kyc-docs";
import { Badge, Body, Button, Card, ErrorBox, Field, LoadingCards, Screen, Segmented, Title } from "@/components/ui";
import { api } from "@/lib/api";
import { clearKycDraft, loadKycDraft, saveKycDraft } from "@/lib/kyc-draft";
import { color, space, type } from "@/lib/theme";

type Kyc = {
  full_name: string; phone: string; email?: string; date_of_birth: string; gender: string; occupation: string;
  emergency_contact_name: string; emergency_contact_phone: string; house_flat_no: string; street: string; landmark: string;
  city: string; state: string; pincode: string; kyc_status: string; kyc_submitted: boolean; kyc_notes?: string | null;
  days_left: number | null; enabled: boolean;
};
const STEPS = ["About you", "Address", "ID photos"] as const;
const DRAFT_FIELDS = [
  "date_of_birth", "gender", "occupation", "emergency_contact_name", "emergency_contact_phone",
  "house_flat_no", "street", "landmark", "city", "state", "pincode",
] as const;

type FieldErrors = Partial<Record<string, string>>;

function validateAbout(k: Kyc): FieldErrors {
  const e: FieldErrors = {};
  if (!/^\d{4}-\d{2}-\d{2}$/.test(k.date_of_birth)) e.date_of_birth = "Use the format YYYY-MM-DD, e.g. 1998-05-21.";
  if (!k.gender) e.gender = "Select one.";
  if (!k.occupation.trim() || k.occupation.trim().length < 2) e.occupation = "Tell us what you do.";
  if (!k.emergency_contact_name.trim() || k.emergency_contact_name.trim().length < 2) e.emergency_contact_name = "Enter a name.";
  if (k.emergency_contact_phone.replace(/\D/g, "").length !== 10) e.emergency_contact_phone = "Enter a 10-digit mobile number.";
  return e;
}

function validateAddress(k: Kyc): FieldErrors {
  const e: FieldErrors = {};
  if (!k.house_flat_no.trim()) e.house_flat_no = "Required.";
  if (!k.street.trim()) e.street = "Required.";
  if (!k.city.trim()) e.city = "Required.";
  if (!k.state.trim()) e.state = "Required.";
  if (!/^\d{6}$/.test(k.pincode)) e.pincode = "Enter a 6-digit PIN code.";
  return e;
}

/** A resident the owner added finishes their own details and KYC here. */
export default function CompleteKyc() {
  const [k, setK] = useState<Kyc | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [step, setStep] = useState(0);
  const [agreed, setAgreed] = useState(false); // never saved in the draft: they tick it each time they send
  const [method, setMethod] = useState<Method>("Aadhaar + PAN");
  const [docs, setDocs] = useState<Docs>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [draftReady, setDraftReady] = useState(false);

  useEffect(() => {
    api<Kyc>("/resident/kyc").then(async (server) => {
      const draft = !server.kyc_submitted ? await loadKycDraft(server.phone) : null;
      if (draft) {
        setK({ ...server, ...draft.fields } as Kyc);
        setStep(Math.min(Math.max(draft.step, 0), 2));
      } else {
        setK(server);
      }
      setDraftReady(true);
    }).catch((e) => setLoadError((e as Error).message));
  }, []);

  // Autosaves on every change so closing the app mid-fill and reopening it picks back up --
  // a draft is only useful once the real data has loaded and isn't already submitted.
  useEffect(() => {
    if (!draftReady || !k || k.kyc_submitted) return;
    const fields: Record<string, string> = {};
    for (const f of DRAFT_FIELDS) fields[f] = (k as unknown as Record<string, string>)[f] ?? "";
    saveKycDraft({ phone: k.phone, step, fields });
  }, [k, step, draftReady]);

  const set = (key: keyof Kyc) => (v: string) => {
    setK((p) => (p ? { ...p, [key]: v } : p));
    setFieldErrors((e) => (e[key as string] ? { ...e, [key as string]: undefined } : e));
  };

  const docsValid = neededDocs(method).every((d) => docs[d]);

  async function submit() {
    if (!k || !agreed) return;
    setBusy(true); setError(null);
    try {
      const form = new FormData();
      const fields = { date_of_birth: k.date_of_birth, gender: k.gender, occupation: k.occupation, emergency_contact_name: k.emergency_contact_name,
        emergency_contact_phone: k.emergency_contact_phone.replace(/\D/g, "").slice(-10), house_flat_no: k.house_flat_no, street: k.street,
        landmark: k.landmark, city: k.city, state: k.state, pincode: k.pincode, verification_method: method,
        consent_version: POLICY_VERSION };
      Object.entries(fields).forEach(([key, v]) => form.append(key, v));
      await appendDocs(form, method, docs);
      await api("/resident/kyc", { method: "POST", body: form });
      await clearKycDraft();
      setDone(true);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  /** Validates the step being left; only advances (or lets Send-for-checking proceed) when
   * every field in it is valid, and otherwise marks exactly what's wrong in red. */
  function continueFrom(from: 0 | 1) {
    if (!k) return;
    const errors = from === 0 ? validateAbout(k) : validateAddress(k);
    setFieldErrors(errors);
    if (Object.keys(errors).length === 0) setStep(from + 1);
  }

  const back = () => (step > 0 && !done ? setStep(step - 1) : router.canGoBack() ? router.back() : router.replace("/resident"));

  if (done || k?.kyc_status === "VERIFIED") {
    const verified = k?.kyc_status === "VERIFIED";
    return (
      <Screen narrow>
        <View style={{ alignItems: "center", marginTop: space(20), gap: space(3) }}>
          {verified ? <CheckCircle size={64} weight="fill" color={color.ok} /> : <Clock size={56} color={color.ink} weight="light" />}
          <Text style={[type.h1, { color: color.ink, textAlign: "center" }]}>{verified ? "KYC verified" : "Sent for checking"}</Text>
          <Body muted style={{ textAlign: "center", maxWidth: 320 }}>
            {verified ? "Your documents are verified. Nothing else to do." : "Your PG will now check your documents. Once they verify them, you're all set."}
          </Body>
          <Button title="Done" onPress={() => router.replace("/resident")} style={{ alignSelf: "stretch", marginTop: space(6) }} />
        </View>
      </Screen>
    );
  }

  return (
    <Screen narrow>
      <Pressable onPress={back} hitSlop={12} style={{ marginTop: space(3), flexDirection: "row", alignItems: "center", gap: space(1), alignSelf: "flex-start" }} accessibilityLabel="Back">
        <ArrowLeft size={24} color={color.ink} />
        <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>Back</Text>
      </Pressable>
      {loadError ? <View style={{ marginTop: space(6) }}><ErrorBox message={loadError} /></View> : !k ? <View style={{ marginTop: space(6) }}><LoadingCards /></View> : (
        <>
          <View style={{ flexDirection: "row", gap: 6, marginTop: space(5) }}>
            {STEPS.map((s, i) => <View key={s} style={{ flex: 1, height: 4, borderRadius: 2, backgroundColor: i <= step ? color.ink : color.line }} />)}
          </View>
          {k.kyc_status === "REJECTED" && k.kyc_notes ? (
            <Card tone="cream" style={{ marginTop: space(4), gap: space(1) }}>
              <Text style={[type.label, { color: color.bad }]}>Your PG asked you to send it again</Text>
              <Body>{k.kyc_notes}</Body>
            </Card>
          ) : null}
          {k.days_left !== null ? (
            <View style={{ marginTop: space(4) }}>
              <Badge label={k.days_left > 0 ? `${k.days_left} day${k.days_left === 1 ? "" : "s"} left to finish` : "Deadline passed"} tone={k.days_left > 2 ? "neutral" : "warn"} />
            </View>
          ) : null}

          {step === 0 && (
            <>
              <Title sub={`Hi ${k.full_name.split(" ")[0]}. Your PG added you; finish your details to keep using the app.`}>About you</Title>
              <Field label="Date of birth" value={k.date_of_birth} onChangeText={set("date_of_birth")} placeholder="YYYY-MM-DD" keyboardType="numbers-and-punctuation" maxLength={10} error={fieldErrors.date_of_birth} />
              <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Gender</Text>
              <Segmented value={k.gender} onChange={set("gender")} options={[{ value: "Female", label: "Female" }, { value: "Male", label: "Male" }, { value: "Other", label: "Other" }]} />
              {fieldErrors.gender ? <Text style={[type.small, { color: color.bad, marginTop: space(1.5) }]}>{fieldErrors.gender}</Text> : null}
              <View style={{ height: space(4) }} />
              <Field label="Occupation" value={k.occupation} onChangeText={set("occupation")} placeholder="Student, software engineer..." error={fieldErrors.occupation} />
              <Field label="Emergency contact name" value={k.emergency_contact_name} onChangeText={set("emergency_contact_name")} error={fieldErrors.emergency_contact_name} />
              <Field label="Emergency contact mobile" value={k.emergency_contact_phone} onChangeText={set("emergency_contact_phone")} keyboardType="phone-pad" error={fieldErrors.emergency_contact_phone} />
              <Button title="Continue" onPress={() => continueFrom(0)} />
            </>
          )}
          {step === 1 && (
            <>
              <Title sub="Your permanent home address.">Address</Title>
              <Field label="House / flat no." value={k.house_flat_no} onChangeText={set("house_flat_no")} error={fieldErrors.house_flat_no} />
              <Field label="Street" value={k.street} onChangeText={set("street")} error={fieldErrors.street} />
              <Field label="Landmark (optional)" value={k.landmark} onChangeText={set("landmark")} />
              <Field label="City" value={k.city} onChangeText={set("city")} error={fieldErrors.city} />
              <Field label="State" value={k.state} onChangeText={set("state")} error={fieldErrors.state} />
              <Field label="PIN code" value={k.pincode} onChangeText={(t) => set("pincode")(t.replace(/\D/g, "").slice(0, 6))} keyboardType="number-pad" error={fieldErrors.pincode} />
              <Button title="Continue" onPress={() => continueFrom(1)} />
            </>
          )}
          {step === 2 && (
            <>
              <Title sub="Clear photos, all four corners visible. Stored encrypted; only your PG can see them.">Your ID</Title>
              <KycDocPicker method={method} onMethod={setMethod} docs={docs} onDocs={setDocs} onError={setError} />
              <ConsentBox checked={agreed} onChange={setAgreed} />
              {error ? <View style={{ marginTop: space(4) }}><ErrorBox message={error} /></View> : null}
              <Button title="Send for checking" onPress={submit} loading={busy} disabled={!docsValid || !agreed} style={{ marginTop: space(6) }} />
            </>
          )}
        </>
      )}
    </Screen>
  );
}
