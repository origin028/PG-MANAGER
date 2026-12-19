"use client";
import { useEffect, useState, type FormEvent } from "react";
import { AnimatePresence, motion } from "motion/react";
import { CaretDown, CheckCircle, WarningCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { API_URL } from "@/lib/config";

type Home = { id: string; name: string; city?: string };
type State = { kind: "idle" } | { kind: "sending" } | { kind: "done" } | { kind: "error"; message: string };

const field =
  "h-13 w-full rounded-2xl border border-ink/15 bg-bg px-4 text-[16px] text-ink placeholder:text-ink-3 transition-[border-color,background-color,box-shadow] focus:border-leaf focus:bg-paper focus:shadow-[0_0_0_4px_rgb(47_107_71/0.15)] focus:outline-none aria-[invalid=true]:border-red-700";

/** The API answers with `{success, data}`; one deployment returns a bare array. Accept both. */
const listOf = (j: unknown): Home[] =>
  Array.isArray(j) ? j : Array.isArray((j as { data?: unknown })?.data) ? (j as { data: Home[] }).data : [];

export function VisitForm() {
  const [homes, setHomes] = useState<Home[] | null>(null);
  const [state, setState] = useState<State>({ kind: "idle" });
  const [phoneError, setPhoneError] = useState<string | null>(null);
  const [homesFailed, setHomesFailed] = useState(false);

  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`${API_URL}/api/v1/auth/resident/properties`, { signal: ctrl.signal })
      .then((r) => { if (!r.ok) throw new Error(`${r.status}`); return r.json(); })
      .then((j) => setHomes(listOf(j)))
      .catch((e) => { if (e?.name !== "AbortError") { setHomes([]); setHomesFailed(true); } });
    return () => ctrl.abort();
  }, []);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const digits = String(f.get("phone") ?? "").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, "");
    if (!/^[6-9]\d{9}$/.test(digits)) { setPhoneError("Enter a 10-digit Indian mobile number."); return; }
    setPhoneError(null);
    if (String(f.get("name") ?? "").trim().length < 2) { setState({ kind: "error", message: "Enter your name." }); return; }
    if (!f.get("property_id")) { setState({ kind: "error", message: "Choose a home to visit." }); return; }
    f.set("phone", digits);
    setState({ kind: "sending" });
    try {
      const res = await fetch(`${API_URL}/api/v1/public/enquiries`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(f)),
      });
      const j = await res.json().catch(() => null);
      if (!res.ok) {
        const details = j?.error?.details;
        const msg = Array.isArray(details) && details.length ? String(details[0]).split(": ").pop() : j?.error?.message;
        throw new Error(msg || "We could not send that. Please try again, or call us.");
      }
      setState({ kind: "done" });
    } catch (err) {
      const offline = err instanceof TypeError;
      setState({ kind: "error", message: offline ? "Could not reach us. Check your connection and try again." : (err as Error).message });
    }
  }

  return (
    <AnimatePresence mode="wait" initial={false}>
      {state.kind === "done" ? (
        <motion.div
          key="done"
          initial={{ opacity: 0, scale: 0.96 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ type: "spring", stiffness: 200, damping: 22 }}
          className="flex min-h-[420px] flex-col items-start justify-center gap-4 rounded-[28px] bg-paper p-8"
          role="status"
        >
          <motion.span initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ delay: 0.1, type: "spring", stiffness: 260, damping: 14 }}>
            <CheckCircle size={44} weight="duotone" className="text-leaf" />
          </motion.span>
          <p className="text-3xl font-semibold tracking-[-0.03em]">Thanks. We will call you shortly.</p>
          <p className="text-ink-2">Usually within a few hours, between 9am and 8pm.</p>
        </motion.div>
      ) : (
        <motion.form
          key="form"
          exit={{ opacity: 0, scale: 0.98 }}
          onSubmit={submit}
          noValidate
          className="grid gap-5 rounded-[28px] bg-paper p-6 shadow-[0_30px_60px_-25px_rgb(18_19_16/0.4)] md:p-8"
        >
          <div className="grid gap-2">
            <label htmlFor="name" className="text-sm font-medium">Your name</label>
            <input id="name" name="name" required minLength={2} autoComplete="name" className={field} />
          </div>
          <div className="grid gap-2">
            <label htmlFor="phone" className="text-sm font-medium">Mobile number</label>
            <input
              id="phone" name="phone" required inputMode="tel" autoComplete="tel"
              aria-invalid={phoneError ? true : undefined} aria-describedby="phone-help"
              onChange={() => phoneError && setPhoneError(null)}
              className={field}
            />
            <p id="phone-help" className={`text-sm ${phoneError ? "text-red-700" : "text-ink-3"}`}>{phoneError ?? "We only use it to call you about the visit."}</p>
          </div>
          <div className="grid gap-2">
            <label htmlFor="property_id" className="text-sm font-medium">Home</label>
            <div className="relative">
              <select id="property_id" name="property_id" required disabled={!homes?.length} className={`${field} appearance-none pr-11 disabled:opacity-60`} defaultValue="">
                <option value="" disabled>{homes === null ? "Loading homes..." : homes.length ? "Choose a home" : homesFailed ? "Couldn't load homes. Refresh the page." : "No homes listed right now"}</option>
                {homes?.map((h) => <option key={h.id} value={h.id}>{h.city ? `${h.name}, ${h.city}` : h.name}</option>)}
              </select>
              <CaretDown size={16} className="pointer-events-none absolute top-1/2 right-4 -translate-y-1/2 text-ink-3" />
            </div>
          </div>
          {/* Honeypot for bots. Hidden from people and screen readers. */}
          <input name="website" tabIndex={-1} autoComplete="off" aria-hidden className="hidden" />
          {state.kind === "error" && (
            <p role="alert" className="flex items-start gap-2 rounded-2xl bg-red-50 px-4 py-3 text-sm text-red-800">
              <WarningCircle size={18} className="mt-px shrink-0" /> {state.message}
            </p>
          )}
          <Button type="submit" disabled={state.kind === "sending" || !homes?.length} className="mt-1 w-full">
            {state.kind === "sending" ? "Sending..." : "Book a visit"}
          </Button>
        </motion.form>
      )}
    </AnimatePresence>
  );
}
