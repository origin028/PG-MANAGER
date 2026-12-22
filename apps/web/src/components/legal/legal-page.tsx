import Link from "next/link";
import type { ReactNode } from "react";
import { Logo } from "@/components/ui/brand";
import { POLICY_UPDATED, POLICY_VERSION } from "@/lib/legal";

/** Fill-in-the-blank text, highlighted so nobody can miss it before launch. */
export function Blank({ children }: { children: ReactNode }) {
  return <mark className="rounded bg-amber-100 px-1 font-medium text-amber-900">{children}</mark>;
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="text-2xl font-semibold tracking-[-0.03em]">{title}</h2>
      <div className="mt-3 grid gap-3 text-[16px] leading-relaxed text-ink-2 [&_li]:ml-5 [&_li]:list-disc">{children}</div>
    </section>
  );
}

/** Shared frame for the Privacy Policy, Terms and account deletion pages. */
export function LegalPage({ title, children, draft = true }: { title: string; children: ReactNode; draft?: boolean }) {
  return (
    <main className="mx-auto max-w-3xl px-5 py-12 md:px-8 md:py-16">
      <Link href="/" className="inline-flex"><Logo /></Link>
      {draft && (
        <p role="note" className="mt-10 rounded-2xl border border-amber-300 bg-amber-50 px-5 py-4 text-sm leading-relaxed text-amber-900">
          <strong>Draft for legal review.</strong> This text has not been checked by a lawyer yet. Everything marked like{" "}
          <Blank>[THIS]</Blank> must be filled in, and the whole page reviewed, before it is relied on.
        </p>
      )}
      <h1 className="mt-8 text-4xl leading-[1.05] font-semibold tracking-[-0.045em] md:text-5xl">{title}</h1>
      <p className="mt-3 text-sm text-ink-3">Last updated {POLICY_UPDATED} · version {POLICY_VERSION}</p>
      {children}
      <nav aria-label="Legal" className="mt-16 flex flex-wrap gap-x-6 gap-y-2 border-t border-line pt-6 text-sm text-ink-3">
        <Link href="/privacy" className="hover:text-ink">Privacy Policy</Link>
        <Link href="/terms" className="hover:text-ink">Terms</Link>
        <Link href="/delete-account" className="hover:text-ink">Delete your account</Link>
        <Link href="/" className="hover:text-ink">Home</Link>
      </nav>
    </main>
  );
}
