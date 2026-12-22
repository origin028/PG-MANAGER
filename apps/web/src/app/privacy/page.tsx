import type { Metadata } from "next";
import Link from "next/link";
import { Blank, LegalPage, Section } from "@/components/legal/legal-page";
import { PLACEHOLDER as P } from "@/lib/legal";

export const metadata: Metadata = { title: "Privacy Policy (draft)", robots: { index: false } };

export default function Privacy() {
  return (
    <LegalPage title="Privacy Policy">
      <Section title="Who we are">
        <p>
          Smart Group PGs is run by <Blank>{P.company}</Blank>, <Blank>{P.address}</Blank> (&quot;we&quot;, &quot;us&quot;).
          We run the PG homes and the Smart Group PGs app and website. We decide how your personal data is used, so we are
          the Data Fiduciary for it under India&apos;s Digital Personal Data Protection Act, 2023.
        </p>
        <p>Contact us at <Blank>{P.email}</Blank> or <Blank>{P.phone}</Blank>.</p>
      </Section>

      <Section title="What we collect">
        <ul>
          <li>Your name, mobile number, email address, date of birth, gender and occupation.</li>
          <li>Your home address and an emergency contact&apos;s name and number.</li>
          <li>Photos of your ID documents (for example Aadhaar, PAN or passport) and, if asked, a selfie, to verify who you are.</li>
          <li>Your room, bed, rent, deposit, payments and receipts.</li>
          <li>Complaints and photos you send us, meal passes you scan, and attendance from the entry system.</li>
          <li>When you ask to visit from this website: your name, number and the home you picked.</li>
          <li>Technical data needed to run the service, such as sign-in sessions, error logs and the address your request came from.</li>
        </ul>
      </Section>

      <Section title="Why we use it">
        <ul>
          <li>To give you a room and run your stay: rent, receipts, meals, complaints and notices.</li>
          <li>To verify your identity before you move in, as police and local rules for paying guests may require.</li>
          <li>To contact you, or your emergency contact in an emergency.</li>
          <li>To keep accounts and records the law requires us to keep.</li>
          <li>To keep the service secure and fix problems.</li>
        </ul>
        <p>
          We ask for your consent before you send ID photos. You can withdraw it at any time (see &quot;Your rights&quot;);
          we may then be unable to keep your booking if verification is required.
        </p>
      </Section>

      <Section title="Who can see it">
        <p>
          Only our staff who need it for your stay, such as the PG owner and managers. ID photos are stored encrypted and
          only the owner can open them. Kitchen staff see only what they need to serve meals.
        </p>
        <p>
          We use service providers to run the app: cloud hosting and database (Google Cloud, Render, Vercel), email delivery
          and app notifications. They process data only on our instructions. We do not sell your data or use it for advertising.
        </p>
        <p>We share data with police or authorities only when the law requires it.</p>
      </Section>

      <Section title="How long we keep it">
        <p>
          We keep your data while you live with us and for <Blank>{P.retention}</Blank> after you move out. Payment and
          tax records may have to be kept longer by law. ID photos are deleted <Blank>[ID PHOTO RETENTION PERIOD]</Blank> after
          you move out, unless the law requires otherwise.
        </p>
      </Section>

      <Section title="Your rights">
        <ul>
          <li>Ask what data we hold about you, and get it corrected or completed.</li>
          <li>Withdraw consent, and ask us to delete your data. Records the law makes us keep, such as payments, stay.</li>
          <li>Name someone to exercise these rights for you if you die or cannot do so yourself.</li>
          <li>Complain to us, and if we do not resolve it, to the Data Protection Board of India.</li>
        </ul>
        <p>
          To ask for deletion, use &quot;Delete my account&quot; on the Me tab in the app, or the{" "}
          <Link href="/delete-account" className="text-leaf underline">account deletion form</Link>. The PG office will
          contact you to confirm it is you before anything is deleted.
        </p>
      </Section>

      <Section title="Grievance officer">
        <p><Blank>{P.officer}</Blank>, <Blank>{P.email}</Blank>, <Blank>{P.address}</Blank>. We reply within <Blank>[RESPONSE TIME]</Blank>.</p>
      </Section>

      <Section title="Changes">
        <p>
          If we change this policy we will update the date and version above and tell you in the app. If the change needs
          your consent, we will ask again.
        </p>
      </Section>
    </LegalPage>
  );
}
