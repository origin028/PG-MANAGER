import { ButtonLink } from "@/components/ui/button";
import { HeroPhotos } from "./hero-photos";

const line1 = ["Live", "well."];
const line2 = ["Pay", "once."];

/** Word-by-word rise, rendered on the server so the headline is in the first paint (CSS animation). */
function Words({ words, offset }: { words: string[]; offset: number }) {
  return (
    <span className="block">
      {words.map((w, i) => (
        <span key={w} className="rise-word">
          <span style={{ "--i": offset + i } as React.CSSProperties}>{w}</span>
          {i < words.length - 1 ? " " : null}
        </span>
      ))}
    </span>
  );
}

/** Asymmetric split hero: message left, the real building and rooms right. */
export function Hero() {
  return (
    <section className="relative overflow-hidden">
      <div className="mx-auto grid min-h-[100dvh] max-w-7xl items-center gap-12 px-5 pt-24 pb-12 md:px-8 lg:grid-cols-[1.05fr_1fr] lg:gap-8 lg:pt-20 lg:pb-16">
        <div className="max-w-xl">
          <h1 className="text-[18vw] leading-[0.92] font-semibold tracking-[-0.055em] sm:text-8xl lg:text-[112px]">
            <Words words={line1} offset={0} />
            <Words words={line2} offset={2} />
          </h1>
          <p className="fade-in mt-7 max-w-[38ch] text-lg leading-relaxed text-ink-2 md:text-xl" style={{ "--d": "0.45s" } as React.CSSProperties}>
            Furnished rooms, home-cooked meals, housekeeping and fingerprint entry. All in one monthly rent.
          </p>
          <div className="fade-in mt-9 flex flex-wrap items-center gap-3" style={{ "--d": "0.6s" } as React.CSSProperties}>
            <ButtonLink href="#visit">Book a visit</ButtonLink>
            <ButtonLink href="#rooms" variant="outline">See the rooms</ButtonLink>
          </div>
        </div>
        <HeroPhotos />
      </div>
    </section>
  );
}
