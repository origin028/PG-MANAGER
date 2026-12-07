import Image from "next/image";
import { Armchair, Broom, ChatCircleDots, Fingerprint, IdentificationCard, Receipt } from "@phosphor-icons/react/dist/ssr";
import { Reveal } from "@/components/ui/reveal";
import { SpotlightTile } from "./spotlight-tile";
import { PHOTO } from "@/lib/photos";

const tiles = [
  { icon: Armchair, title: "Fully furnished", line: "Bed, wardrobe and study table." },
  { icon: Broom, title: "Housekeeping", line: "Rooms and common areas kept clean." },
  { icon: Fingerprint, title: "Fingerprint entry", line: "Only residents get in." },
  { icon: ChatCircleDots, title: "Complaints in the app", line: "Tracked until they are fixed." },
  { icon: Receipt, title: "Rent by UPI", line: "Pay and keep receipts in the app." },
  { icon: IdentificationCard, title: "Online KYC", line: "Upload from your phone. No photocopies." },
];

/**
 * Bento: 8 cells for 8 items. A photo anchor (meals), a brand-green statement tile, and six feature
 * tiles with a cursor spotlight. 4 columns on desktop, 2 on tablets, 1 on phones.
 */
export function Amenities() {
  return (
    <section id="included" className="scroll-mt-16 bg-paper py-28 md:py-36">
      <div className="mx-auto max-w-7xl px-5 md:px-8">
        <Reveal>
          <h2 className="max-w-[14ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">Everything is included.</h2>
        </Reveal>

        <div className="mt-14 grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:gap-4">
          <Reveal className="sm:col-span-2 lg:row-span-2">
            <figure className="group relative h-full min-h-[360px] overflow-hidden rounded-[28px] bg-bg-2">
              <Image src={PHOTO.counter.src} alt={PHOTO.counter.alt} fill placeholder="blur" sizes="(min-width: 1024px) 50vw, 100vw"
                className="object-cover transition-transform duration-[1400ms] ease-[cubic-bezier(0.16,1,0.3,1)] group-hover:scale-[1.04]" />
              <div className="absolute inset-0 bg-gradient-to-t from-ink/80 via-ink/20 to-transparent" />
              <figcaption className="absolute inset-x-0 bottom-0 p-7 text-paper">
                <p className="text-3xl font-semibold tracking-[-0.04em] md:text-4xl">Meals included.</p>
                <p className="mt-1.5 max-w-[36ch] text-[15px] text-paper/85">Home-style food from a fixed weekly menu, served in the dining hall.</p>
              </figcaption>
            </figure>
          </Reveal>

          <Reveal className="sm:col-span-2" delay={0.08}>
            <div className="flex h-full min-h-[180px] flex-col justify-between rounded-[28px] bg-leaf p-7 text-paper">
              <p className="text-3xl leading-tight font-semibold tracking-[-0.04em] md:text-4xl">One rent.<br />Nothing extra.</p>
              <p className="mt-6 text-[15px] text-paper/85">Room, food, cleaning and security in a single monthly payment.</p>
            </div>
          </Reveal>

          {tiles.map((t, i) => (
            <Reveal key={t.title} delay={0.12 + (i % 4) * 0.06}>
              <SpotlightTile>
                <t.icon size={30} weight="duotone" className="text-leaf" />
                <div className="mt-10">
                  <h3 className="text-[18px] font-semibold tracking-tight">{t.title}</h3>
                  <p className="mt-1 text-[14px] leading-relaxed text-ink-3">{t.line}</p>
                </div>
              </SpotlightTile>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
