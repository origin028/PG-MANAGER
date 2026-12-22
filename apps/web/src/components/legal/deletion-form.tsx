"use client";
import { useState, type FormEvent } from "react";
import { CheckCircle, WarningCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { API_URL } from "@/lib/config";

type State = { kind: "idle" } | { kind: "sending" } | { kind: "done"; message: string } | { kind: "error"; message: string };

const field =
  "h-13 w-full rounded-2xl border border-ink/15 bg-bg px-4 text-[16px] text-ink placeholder:text-ink-3 focus:border-leaf focus:bg-paper focus:outline-none";

/** Sends an account deletion request to the PG office. It only asks: the owner checks it is really
 * the resident and decides what to delete, because payment records may have to be kept. */
export function DeletionForm() {
  const [state, setState] = useState<State>({ kind: "idle" });

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const phone = String(f.get("phone") ?? "").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, "");
    if (String(f.get("name") ?? "").trim().length < 2) return setState({ kind: "error", message: "Enter your name." });
    if (!/^[6-9]\d{9}$/.test(phone)) return setState({ kind: "error", message: "Enter the 10-digit mobile number on your account." });
    f.set("phone", phone);
    setState({ kind: "sending" });
    try {
      const res = await fetch(`${API_URL}/api/v1/public/deletion-requests`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.fromEntries(f)),
      });
      const j = await res.json().catch(() => null);
      if (res.status === 429) throw new Error("Too many requests from here. Please try again in an hour.");
      if (!res.ok) throw new Error(j?.error?.message || "We could not send that. Please try again.");
      setState({ kind: "done", message: j?.message ?? "Request sent." });
    } catch (err) {
      setState({ kind: "error", message: err instanceof TypeError ? "Could not reach us. Check your connection and try again." : (err as Error).message });
    }
  }

  if (state.kind === "done") {
    return (
      <p role="status" className="mt-6 flex items-start gap-3 rounded-2xl bg-leaf-soft px-5 py-4 text-ink">
        <CheckCircle size={22} weight="duotone" className="mt-px shrink-0 text-leaf" /> {state.message}
      </p>
    );
  }
  return (
    <form onSubmit={submit} noValidate className="mt-6 grid gap-5 rounded-[28px] border border-line bg-paper p-6 md:p-8">
      <div className="grid gap-2">
        <label htmlFor="name" className="text-sm font-medium">Your name</label>
        <input id="name" name="name" required minLength={2} maxLength={120} autoComplete="name" className={field} />
      </div>
      <div className="grid gap-2">
        <label htmlFor="phone" className="text-sm font-medium">Mobile number on your account</label>
        <input id="phone" name="phone" required inputMode="tel" autoComplete="tel" className={field} />
      </div>
      <div className="grid gap-2">
        <label htmlFor="reason" className="text-sm font-medium">Anything we should know <span className="text-ink-3">(optional)</span></label>
        <textarea id="reason" name="reason" maxLength={500} rows={3} className={`${field} h-auto py-3`} />
      </div>
      {/* Honeypot for bots. Hidden from people and screen readers. */}
      <input name="website" tabIndex={-1} autoComplete="off" aria-hidden className="hidden" />
      {state.kind === "error" && (
        <p role="alert" className="flex items-start gap-2 rounded-2xl bg-red-50 px-4 py-3 text-sm text-red-800">
          <WarningCircle size={18} className="mt-px shrink-0" /> {state.message}
        </p>
      )}
      <Button type="submit" disabled={state.kind === "sending"} className="w-full">
        {state.kind === "sending" ? "Sending..." : "Ask to delete my account"}
      </Button>
    </form>
  );
}
