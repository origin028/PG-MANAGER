import type { Metadata } from "next";
import Link from "next/link";
import { DeletionForm } from "@/components/legal/deletion-form";
import { LegalPage, Section } from "@/components/legal/legal-page";

export const metadata: Metadata = { title: "Delete your account" };

export default function DeleteAccount() {
  return (
    <LegalPage title="Delete your account" draft={false}>
      <Section title="How it works">
        <p>
          Residents can ask us to delete their Smart Group PGs account and personal data. In the app, open the Me tab and
          tap &quot;Request deletion&quot;. If you can&apos;t use the app, fill in the form below.
        </p>
        <ul>
          <li>The PG office will contact you on the number you give to check it is really you. Nothing is deleted before that.</li>
          <li>We then delete your account, ID photos and other personal data.</li>
          <li>Rent, payment and tax records that the law requires us to keep are kept for as long as required, then deleted.</li>
        </ul>
        <p>Details are in the <Link href="/privacy" className="text-leaf underline">Privacy Policy</Link>.</p>
      </Section>
      <DeletionForm />
    </LegalPage>
  );
}
