import { Armchair, Broom, CookingPot, Fingerprint, HandCoins, IdentificationCard, Receipt, ShieldCheck } from "@phosphor-icons/react/dist/ssr";

const facts = [
  { icon: CookingPot, label: "Meals included" },
  { icon: Fingerprint, label: "Fingerprint entry" },
  { icon: HandCoins, label: "50% deposit back" },
  { icon: Broom, label: "Housekeeping" },
  { icon: Armchair, label: "Fully furnished" },
  { icon: ShieldCheck, label: "Women-only homes" },
  { icon: Receipt, label: "Rent by UPI" },
  { icon: IdentificationCard, label: "Online KYC" },
];

/** The one marquee on the page: everything the rent covers, at a glance. Pauses on hover. */
export function Marquee() {
  const row = (hidden: boolean) => (
    <ul className="flex shrink-0 items-center" aria-hidden={hidden || undefined}>
      {facts.map((f) => (
        <li key={f.label} className="flex items-center gap-3 px-7 text-2xl font-semibold tracking-[-0.03em] whitespace-nowrap md:px-10 md:text-4xl">
          <f.icon size={30} weight="duotone" className="text-leaf" />
          {f.label}
        </li>
      ))}
    </ul>
  );
  return (
    <section aria-label="Included in your rent" className="marquee-wrap overflow-hidden border-y border-line bg-paper py-6 md:py-8">
      <div className="marquee flex w-max">
        {row(false)}
        {row(true)}
      </div>
    </section>
  );
}
