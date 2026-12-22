import type { Metadata } from "next";
import Link from "next/link";
import { Blank, LegalPage, Section } from "@/components/legal/legal-page";
import { PLACEHOLDER as P } from "@/lib/legal";

export const metadata: Metadata = { title: "Terms (draft)", robots: { index: false } };

export default function Terms() {
  return (
    <LegalPage title="Terms of use">
      <Section title="About these terms">
        <p>
          These terms cover the Smart Group PGs app and website, run by <Blank>{P.company}</Blank>,{" "}
          <Blank>{P.address}</Blank>. Your stay itself (rent, deposit, notice period and house rules) is covered by your
          agreement with the PG. If the two disagree, your stay agreement wins.
        </p>
      </Section>

      <Section title="Your account">
        <ul>
          <li>The app is for residents, the PG owner and PG staff. Keep your password and sign-in codes to yourself.</li>
          <li>Give true details and real ID documents. We may refuse or end access if they are false.</li>
          <li>Tell the PG office straight away if you think someone else has used your account.</li>
        </ul>
      </Section>

      <Section title="Payments">
        <ul>
          <li>Rent and other charges shown in the app are set by the PG under your stay agreement.</li>
          <li>Payments you make by UPI go straight to the PG&apos;s account. A payment counts once the PG has confirmed it, and you then get a receipt in the app.</li>
          <li>If something looks wrong, contact the PG office before paying again.</li>
        </ul>
      </Section>

      <Section title="Using the service fairly">
        <p>
          Do not misuse the app: no trying to see other people&apos;s data, overloading it, or sending anything unlawful or
          abusive in complaints or messages.
        </p>
      </Section>

      <Section title="Availability">
        <p>
          We try to keep the app running but cannot promise it will always be available or error-free. Important notices
          are also given at the PG.
        </p>
      </Section>

      <Section title="Liability">
        <p><Blank>[LIABILITY TERMS TO BE WRITTEN BY A LAWYER]</Blank></p>
      </Section>

      <Section title="Privacy">
        <p>How we handle your data is explained in the <Link href="/privacy" className="text-leaf underline">Privacy Policy</Link>.</p>
      </Section>

      <Section title="Law and disputes">
        <p>These terms are governed by the laws of India. Courts in <Blank>{P.city}</Blank> have jurisdiction.</p>
        <p>Questions: <Blank>{P.email}</Blank>.</p>
      </Section>
    </LegalPage>
  );
}
