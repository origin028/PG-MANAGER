import { CameraView, useCameraPermissions } from "expo-camera";
import { Image } from "expo-image";
import { router, useLocalSearchParams } from "expo-router";
import { useEffect, useRef, useState, type ComponentRef } from "react";
import { BackHandler, Platform, Pressable, Text, View } from "react-native";
import { ArrowClockwise, ArrowLeft, Camera, CheckCircle, Clock } from "@/components/icons";
import { ConsentBox } from "@/components/consent";
import { KycDocPicker, appendDocs, neededDocs, type Docs, type Method } from "@/components/kyc-docs";
import { Body, Button, Card, ErrorBox, Field, Screen, Segmented, Title } from "@/components/ui";
import { api } from "@/lib/api";
import { localToday } from "@/lib/dates";
import { POLICY_VERSION } from "@/lib/legal";
import { goBack } from "@/lib/nav";
import { color, radius, space, type } from "@/lib/theme";
import { appendFile, pickImage } from "@/lib/upload";
import { detectFacesAsync, evaluateFaceInGuide, hasNativeFaceDetectorModule } from "../../../modules/face-detector";

const PHOTO = require("../../../assets/images/pg_property_01.jpg");

type Home = { id: string; name: string; city?: string };

const STEPS = ["About you", "Address", "ID photos", "Selfie", "Verify"] as const;

const last10Digits = (raw: string) => {
  const d = raw.replace(/\D/g, "");
  return d.length >= 10 ? d.slice(-10) : d;
};

/** "DDMMYYYY" -> "YYYY-MM-DD" when it is a real date between 1900 and today, else "". */
function dobIso(d: string): string {
  const [dd, mm, yyyy] = [Number(d.slice(0, 2)), Number(d.slice(2, 4)), Number(d.slice(4, 8))];
  const dt = new Date(Date.UTC(yyyy, mm - 1, dd));
  if (yyyy < 1900 || dt.getUTCFullYear() !== yyyy || dt.getUTCMonth() !== mm - 1 || dt.getUTCDate() !== dd) return "";
  const iso = `${d.slice(4, 8)}-${d.slice(2, 4)}-${d.slice(0, 2)}`;
  return iso <= localToday() ? iso : "";
}

/** Deletes a temporary photo. The file-system code loads on first use (phone only), so it stays
 * out of the sign-up page's first download. */
function deleteTemp(uri: string) {
  import("expo-file-system").then(({ File }) => { try { new File(uri).delete(); } catch { /* ignore temp cleanup failure */ } }, () => {});
}

async function compressSelfie(uri: string): Promise<{ uri: string; name: string; type: string }> {
  const { ImageManipulator, SaveFormat } = await import("expo-image-manipulator");
  const rendered = await ImageManipulator.manipulate(uri).resize({ width: 1000 }).renderAsync();
  let saved = null;
  for (const compress of [0.82, 0.65, 0.5, 0.35]) {
    saved = await rendered.saveAsync({ format: SaveFormat.JPEG, compress, base64: true });
    if (((saved.base64?.length ?? 0) * 3) / 4 <= 700_000) break;
  }
  return { uri: saved!.uri, name: "selfie.jpg", type: "image/jpeg" };
}

export default function Join() {
  const { home } = useLocalSearchParams<{ home?: string }>();
  const [step, setStep] = useState(0);
  const [skipIdDocs, setSkipIdDocs] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const [homes, setHomes] = useState<Home[]>([]);
  // A failed load is not the same as "no homes open": say so and offer a retry.
  const [homesFailed, setHomesFailed] = useState(false);
  const [homesTry, setHomesTry] = useState(0);
  const [f, setF] = useState({
    full_name: "",
    date_of_birth: "",
    gender: "Female",
    occupation: "",
    primary_phone: "",
    email: "",
    emergency_name: "",
    emergency_phone: "",
    house_flat_no: "",
    street: "",
    landmark: "",
    city: "",
    state: "",
    pincode: "",
    property_id: "",
  });
  const [method, setMethod] = useState<Method>("Aadhaar + PAN");
  const [docs, setDocs] = useState<Docs>({});
  const [otp, setOtp] = useState("");
  const [dobText, setDobText] = useState("");
  const [resendIn, setResendIn] = useState(0);
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [faceReady, setFaceReady] = useState(false);
  const [faceHint, setFaceHint] = useState("Position your face inside the oval");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const [camPerm, requestCamPerm] = useCameraPermissions();
  const cameraRef = useRef<ComponentRef<typeof CameraView> | null>(null);
  const inFlightRef = useRef(false);
  const capturedRef = useRef(false);
  const nativeFaceReady = Platform.OS === "android" && hasNativeFaceDetectorModule();

  useEffect(() => {
    api<Home[]>("/auth/resident/properties", { auth: false }).then((h) => {
      setHomes(h);
      const fromQr = home && h.some((x) => x.id === home) ? home : null;
      if (fromQr || h.length === 1) setF((p) => ({ ...p, property_id: fromQr ?? h[0].id }));
    }).catch(() => { setHomes([]); setHomesFailed(true); });
  }, [home, homesTry]);

  // The resend button counts down from 60 s (the server allows one code a minute per number).
  useEffect(() => {
    if (resendIn <= 0) return;
    const t = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(t);
  }, [resendIn]);

  // Android's back button steps back through the form instead of throwing it away.
  useEffect(() => {
    if (step === 0) return;
    const sub = BackHandler.addEventListener("hardwareBackPress", () => { setError(null); setStep(step - 1); return true; });
    return () => sub.remove();
  }, [step]);

  const set = (k: keyof typeof f) => (v: string) => setF((p) => ({ ...p, [k]: v }));

  const mainDigits = last10Digits(f.primary_phone);
  const emergencyDigits = last10Digits(f.emergency_phone);
  const sameMobileError =
    mainDigits.length === 10 && emergencyDigits.length === 10 && mainDigits === emergencyDigits
      ? "Emergency mobile number must be different from the main mobile number."
      : null;

  const idDocsNeeded = neededDocs(method, false);
  const hasAllIdDocs = idDocsNeeded.every((k) => docs[k]);
  const hasSelfie = !!docs.resident_selfie_file;

  const validAbout =
    f.full_name.trim().length > 1 &&
    /^\d{4}-\d{2}-\d{2}$/.test(f.date_of_birth) &&
    f.date_of_birth <= localToday() &&
    mainDigits.length === 10 &&
    /\S+@\S+\.\S+/.test(f.email) &&
    f.emergency_name.trim().length >= 2 &&
    emergencyDigits.length === 10 &&
    !sameMobileError &&
    f.occupation.trim().length > 1;

  const validAddress =
    !!f.house_flat_no.trim() &&
    !!f.street.trim() &&
    !!f.city.trim() &&
    !!f.state.trim() &&
    /^\d{6}$/.test(f.pincode) &&
    !!f.property_id;

  // Real on-device ML Kit face detection loop (updates the oval border to green when positioned).
  // Does NOT auto-capture — resident manually taps Capture once the oval turns green.
  useEffect(() => {
    if (step !== 3 || hasSelfie || !camPerm?.granted || !nativeFaceReady) return;
    let alive = true;
    capturedRef.current = false;

    const timer = setInterval(async () => {
      if (!alive || capturedRef.current || inFlightRef.current || !cameraRef.current) return;
      inFlightRef.current = true;
      let tempUri: string | null = null;
      try {
        const shot = await cameraRef.current.takePictureAsync({ quality: 0.45, shutterSound: false });
        if (!alive || capturedRef.current || !shot?.uri) return;
        tempUri = shot.uri;
        const detection = await detectFacesAsync(shot.uri);
        if (!alive || capturedRef.current) return;
        const verdict = evaluateFaceInGuide(detection);
        setFaceReady(verdict.ready);
        setFaceHint(verdict.message);
      } catch {
        // Keep inactive state on transient camera/low-light errors without breaking the loop
        if (alive && !capturedRef.current) {
          setFaceReady(false);
          setFaceHint("Position your face inside the oval");
        }
      } finally {
        if (tempUri) {
          deleteTemp(tempUri);
        }
        inFlightRef.current = false;
      }
    }, 750);

    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [step, hasSelfie, camPerm?.granted, nativeFaceReady]);

  async function captureSelfie() {
    setError(null);
    if (Platform.OS === "web") {
      try {
        setCapturing(true);
        const picked = await pickImage("library", true, { width: 1000, quality: 0.8 });
        if (picked) setDocs((prev) => ({ ...prev, resident_selfie_file: picked }));
      } catch (e) {
        setError((e as Error).message || "Could not pick selfie.");
      } finally {
        setCapturing(false);
      }
      return;
    }

    if (!camPerm?.granted) {
      const granted = await requestCamPerm();
      if (!granted.granted) {
        setError("Camera permission is required to capture your selfie.");
        return;
      }
    }
    if (!cameraRef.current || capturedRef.current || capturing) return;
    if (nativeFaceReady && !faceReady) return;
    setCapturing(true);
    try {
      const shot = await cameraRef.current.takePictureAsync({ quality: 0.8, shutterSound: false });
      if (!shot?.uri) throw new Error("Could not capture photo.");
      if (nativeFaceReady) {
        const detection = await detectFacesAsync(shot.uri);
        const verdict = evaluateFaceInGuide(detection);
        if (!verdict.ready) {
          setFaceReady(false);
          setFaceHint(verdict.message);
          setError(verdict.message);
          deleteTemp(shot.uri);
          return;
        }
      }
      capturedRef.current = true;
      const compressed = await compressSelfie(shot.uri);
      setDocs((prev) => ({ ...prev, resident_selfie_file: compressed }));
    } catch (e) {
      setError((e as Error).message || "Could not capture selfie. Please try again.");
    } finally {
      setCapturing(false);
    }
  }

  /** Back goes one step back; only the first step leaves the form. */
  function stepBack() {
    if (step > 0) { setError(null); setStep(step - 1); return true; }
    goBack();
    return true;
  }

  async function submit() {
    if (sameMobileError) {
      setError(sameMobileError);
      setStep(0);
      return;
    }
    if (!docs.resident_selfie_file) {
      setError("Please capture a clear selfie before submitting.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      const emergencyContact = `${f.emergency_name.trim()} - ${emergencyDigits}`;
      const fields = {
        full_name: f.full_name.trim(),
        date_of_birth: f.date_of_birth,
        gender: f.gender,
        occupation: f.occupation.trim(),
        primary_phone: mainDigits,
        email: f.email.trim(),
        emergency_contact: emergencyContact,
        house_flat_no: f.house_flat_no.trim(),
        street: f.street.trim(),
        landmark: f.landmark.trim(),
        city: f.city.trim(),
        state: f.state.trim(),
        pincode: f.pincode,
        property_id: f.property_id,
        verification_method: skipIdDocs ? "LATER" : method,
        consent_version: POLICY_VERSION,
      };
      Object.entries(fields).forEach(([k, v]) => form.append(k, v));
      if (!skipIdDocs) {
        await appendDocs(form, method, docs, false);
      }
      // Selfie is ALWAYS mandatory and always uploaded with registration.
      await appendFile(form, "resident_selfie_file", docs.resident_selfie_file);
      const d = await api<{ email_masked?: string }>("/auth/resident/register/otp/request", { method: "POST", body: form, auth: false });
      setSentTo(d.email_masked ?? f.email);
      setStep(4);
      setResendIn(60);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    setBusy(true);
    setError(null);
    try {
      await api("/auth/resident/register/otp/verify", { method: "POST", json: { phone: mainDigits, otp }, auth: false });
      setDone(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Screen narrow photo={PHOTO}>
        <View style={{ alignItems: "center", marginTop: space(20), gap: space(3) }}>
          <Clock size={56} color={color.accent} weight="light" />
          <Text style={[type.h1, { color: color.ink, textAlign: "center" }]}>You&apos;re in the queue</Text>
          <Body muted style={{ textAlign: "center", maxWidth: 300 }}>
            {skipIdDocs
              ? "The owner will approve you and assign your bed. After that, sign in and upload your ID documents."
              : "The owner will check your documents and selfie and assign your bed. You can sign in once approved."}
          </Body>
          <Button title="Back to start" variant="secondary" onPress={() => router.replace("/welcome")} style={{ marginTop: space(6), alignSelf: "stretch" }} />
        </View>
      </Screen>
    );
  }

  return (
    <Screen narrow photo={PHOTO}>
      <Pressable onPress={stepBack} hitSlop={12} style={{ marginTop: space(3) }} accessibilityLabel="Back">
        <ArrowLeft size={24} color={color.ink} />
      </Pressable>
      <View style={{ flexDirection: "row", gap: 6, marginTop: space(5) }}>
        {STEPS.map((s, i) => <View key={s} style={{ flex: 1, height: 4, borderRadius: 2, backgroundColor: i <= step ? color.accent : color.line }} />)}
      </View>

      {step === 0 && (
        <>
          <Title sub="Takes about two minutes.">Join Smart Group PGs</Title>
          <Field label="Full name" value={f.full_name} onChangeText={set("full_name")} autoComplete="name" textContentType="name" />
          {/* Typed, not picked: the calendar opened on this year and took 20 to 34 taps to reach a birth year. */}
          <Field
            label="Date of birth"
            value={dobText}
            onChangeText={(t) => {
              const d = t.replace(/\D/g, "").slice(0, 8);
              const shown = [d.slice(0, 2), d.slice(2, 4), d.slice(4, 8)].filter(Boolean).join("/");
              setDobText(shown);
              set("date_of_birth")(d.length === 8 ? dobIso(d) : "");
            }}
            keyboardType="number-pad"
            placeholder="DD/MM/YYYY"
            maxLength={10}
            error={dobText.length === 10 && !f.date_of_birth ? "Check the date of birth (DD/MM/YYYY)." : null}
            hint="For example 15/08/2003."
          />
          <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Gender</Text>
          <Segmented value={f.gender} onChange={set("gender")} options={[{ value: "Female", label: "Female" }, { value: "Male", label: "Male" }, { value: "Other", label: "Other" }]} />
          <View style={{ height: space(4) }} />
          <Field label="Occupation" value={f.occupation} onChangeText={set("occupation")} placeholder="Student, software engineer..." />
          <Field label="Mobile number" value={f.primary_phone} onChangeText={set("primary_phone")} keyboardType="phone-pad" autoComplete="tel" maxLength={15} />
          <Field label="Email" value={f.email} onChangeText={set("email")} keyboardType="email-address" autoCapitalize="none" autoComplete="email" hint="Verification code will be sent here." />
          <Field label="Emergency contact name" value={f.emergency_name} onChangeText={set("emergency_name")} placeholder="Parent or guardian name" />
          <Field
            label="Emergency mobile number"
            value={f.emergency_phone}
            onChangeText={set("emergency_phone")}
            keyboardType="phone-pad"
            maxLength={15}
            error={sameMobileError}
          />
          <Button title="Continue" onPress={() => setStep(1)} disabled={!validAbout} />
        </>
      )}

      {step === 1 && (
        <>
          <Title sub="Your permanent home address.">Address</Title>
          <Field label="House / flat no." value={f.house_flat_no} onChangeText={set("house_flat_no")} />
          <Field label="Street" value={f.street} onChangeText={set("street")} />
          <Field label="Landmark (optional)" value={f.landmark} onChangeText={set("landmark")} />
          <Field label="City" value={f.city} onChangeText={set("city")} />
          <Field label="State" value={f.state} onChangeText={set("state")} />
          <Field label="PIN code" value={f.pincode} onChangeText={(t) => set("pincode")(t.replace(/\D/g, "").slice(0, 6))} keyboardType="number-pad" />
          {home && f.property_id === home ? (
            <Body muted style={{ marginBottom: space(2) }}>Joining <Text style={{ fontWeight: "700", color: color.ink }}>{homes.find((h) => h.id === home)?.name}</Text></Body>
          ) : <Text style={[type.label, { color: color.ink, marginBottom: space(2) }]}>Which home are you joining?</Text>}
          {home && f.property_id === home ? null : homes.length ? (
            <Segmented value={f.property_id} onChange={set("property_id")} options={homes.map((h) => ({ value: h.id, label: h.name }))} />
          ) : homesFailed ? (
            <ErrorBox message="Couldn't load the list of PGs. Check your internet connection." onRetry={() => { setHomesFailed(false); setHomesTry((n) => n + 1); }} />
          ) : <Body muted>No homes are open for joining right now.</Body>}
          <Button title="Continue" onPress={() => setStep(2)} disabled={!validAddress} style={{ marginTop: space(6) }} />
        </>
      )}

      {step === 2 && (
        <>
          <Title sub="Clear photos with all four corners visible. Next, you'll take a mandatory selfie.">ID documents</Title>
          <KycDocPicker method={method} onMethod={setMethod} docs={docs} onDocs={setDocs} onError={setError} includeSelfie={false} />
          {error ? <View style={{ marginTop: space(4) }}><ErrorBox message={error} /></View> : null}
          <Button title="Continue to selfie" onPress={() => { setError(null); setSkipIdDocs(false); setStep(3); }} disabled={!hasAllIdDocs} style={{ marginTop: space(6) }} />
          <Pressable onPress={() => { setError(null); setSkipIdDocs(true); setStep(3); }} style={{ marginTop: space(5), alignSelf: "center" }} accessibilityRole="button">
            <Text style={[type.label, { color: color.ink }]}>Add ID photos later</Text>
          </Pressable>
        </>
      )}

      {step === 3 && (
        <>
          <Title sub="A clear front-facing selfie is mandatory to complete registration.">Take your selfie</Title>

          {docs.resident_selfie_file ? (
            <Card style={{ alignItems: "center", gap: space(4), paddingVertical: space(6) }}>
              <View style={{ position: "relative" }}>
                <Image
                  source={docs.resident_selfie_file.uri}
                  style={{ width: 210, height: 210, borderRadius: 105, borderWidth: 3, borderColor: color.ok, backgroundColor: color.cream }}
                  contentFit="cover"
                />
                <View style={{ position: "absolute", bottom: 6, right: 6, backgroundColor: color.card, borderRadius: 99 }}>
                  <CheckCircle size={32} color={color.ok} weight="fill" />
                </View>
              </View>
              <Text style={[type.label, { color: color.ok }]}>Selfie captured</Text>
              <Button
                title="Retake selfie"
                variant="secondary"
                icon={<ArrowClockwise size={18} color={color.ink} />}
                onPress={() => {
                  capturedRef.current = false;
                  setFaceReady(false);
                  setFaceHint("Position your face inside the oval");
                  setDocs((prev) => ({ ...prev, resident_selfie_file: undefined }));
                  setError(null);
                }}
              />
            </Card>
          ) : Platform.OS === "web" ? (
            <Card style={{ alignItems: "center", gap: space(3), paddingVertical: space(6) }}>
              <View style={{ width: 96, height: 96, borderRadius: 48, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
                <Camera size={40} color={color.accent} />
              </View>
              <Body muted style={{ textAlign: "center" }}>Upload a clear front-facing photo of yourself.</Body>
              <Button title="Choose selfie photo" icon={<Camera size={18} color={color.onAccent} />} loading={capturing} onPress={captureSelfie} />
            </Card>
          ) : !camPerm?.granted ? (
            <Card style={{ alignItems: "center", gap: space(3), paddingVertical: space(6) }}>
              <View style={{ width: 84, height: 84, borderRadius: 42, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
                <Camera size={38} color={color.accent} />
              </View>
              <Text style={[type.label, { color: color.ink, textAlign: "center" }]}>Camera access needed</Text>
              <Body muted style={{ textAlign: "center" }}>Allow camera access to take your mandatory verification selfie.</Body>
              <Button title="Allow camera" onPress={requestCamPerm} />
            </Card>
          ) : (
            <View style={{ gap: space(3) }}>
              <View style={{ height: 356, borderRadius: radius.lg, overflow: "hidden", backgroundColor: "#000", position: "relative" }}>
                <CameraView ref={cameraRef} style={{ flex: 1 }} facing="front" />
                <View pointerEvents="none" style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0, alignItems: "center", justifyContent: "center" }}>
                  <View
                    style={{
                      width: "58%",
                      maxWidth: 210,
                      aspectRatio: 0.74,
                      borderRadius: 999,
                      borderWidth: faceReady ? 4 : 2.5,
                      borderColor: faceReady ? "#22c55e" : "#ffffffcc",
                      borderStyle: faceReady ? "solid" : "dashed",
                    }}
                  />
                </View>
                <View style={{ position: "absolute", bottom: space(3), left: space(3), right: space(3), alignItems: "center" }}>
                  <View style={{ backgroundColor: faceReady ? "#166534dd" : "#000000aa", borderRadius: radius.pill, paddingHorizontal: space(3.5), paddingVertical: space(1.5) }}>
                    <Text style={[type.small, { color: "#ffffff", fontWeight: "600", textAlign: "center" }]}>
                      {nativeFaceReady ? faceHint : "Position your face inside the oval"}
                    </Text>
                  </View>
                </View>
              </View>
              <Button
                title="Capture selfie"
                icon={<Camera size={20} color={nativeFaceReady && !faceReady ? color.ink3 : color.onAccent} weight="bold" />}
                loading={capturing}
                disabled={capturing || (nativeFaceReady && !faceReady)}
                onPress={captureSelfie}
              />
            </View>
          )}

          <View style={{ marginTop: space(4) }}>
            <ConsentBox checked={agreed} onChange={setAgreed} />
          </View>
          {error ? <View style={{ marginTop: space(3) }}><ErrorBox message={error} /></View> : null}
          <Button
            title="Submit and verify email"
            onPress={submit}
            loading={busy}
            disabled={!hasSelfie || !agreed || busy}
            style={{ marginTop: space(5) }}
          />
        </>
      )}

      {step === 4 && (
        <>
          <Title sub={`Enter the 6-digit code we sent to ${sentTo}.`}>Verify your email</Title>
          <Field label="6-digit code" value={otp} onChangeText={(t) => setOtp(t.replace(/\D/g, "").slice(0, 6))} keyboardType="number-pad" autoComplete="one-time-code" textContentType="oneTimeCode" autoFocus />
          {error ? <ErrorBox message={error} /> : null}
          <Button title="Finish" onPress={verify} loading={busy} disabled={otp.length !== 6} style={{ marginTop: space(2) }} />
          <Button title={resendIn > 0 ? `Resend code in ${resendIn}s` : "Resend code"} variant="secondary" onPress={() => { setOtp(""); submit(); }} disabled={busy || resendIn > 0} style={{ marginTop: space(2) }} />
          <Button title="Wrong email? Change it" variant="ghost" onPress={() => { setError(null); setOtp(""); setStep(0); }} disabled={busy} />
        </>
      )}
    </Screen>
  );
}
