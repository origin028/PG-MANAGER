import Image from "next/image";
import { Reveal } from "@/components/ui/reveal";
import { Logo } from "@/components/ui/brand";
import { APP_URL } from "@/lib/config";
import { PHOTO } from "@/lib/photos";
import { VisitForm } from "./visit-form";

/** Booking: the form sits on a real photo of the lounge, so the last thing seen is the place itself. */
export function Visit() {
  return (
    <section id="visit" className="mx-auto max-w-7xl scroll-mt-16 px-5 py-28 md:px-8 md:py-36">
      <div className="grid items-center gap-12 lg:grid-cols-[0.9fr_1.1fr]">
        <div>
          <Reveal>
            <h2 className="text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">Come see it.</h2>
          </Reveal>
          <Reveal delay={0.08}>
            <p className="mt-6 max-w-[34ch] text-lg leading-relaxed text-ink-2">Leave your number and pick a home. We will call you to set up a visit.</p>
          </Reveal>
        </div>
        <Reveal delay={0.1}>
          <div className="relative overflow-hidden rounded-[36px] p-3 sm:p-6 md:p-10">
            <Image src={PHOTO.lounge.src} alt="" fill placeholder="blur" sizes="(min-width: 1024px) 55vw, 100vw" className="object-cover" />
            <div className="absolute inset-0 bg-ink/25" />
            <div className="relative"><VisitForm /></div>
          </div>
        </Reveal>
      </div>
    </section>
  );
}

export function Footer() {
  return (
    <footer className="bg-ink text-paper">
      <div className="mx-auto max-w-7xl px-5 pt-20 pb-10 md:px-8">
        <div className="grid gap-12 md:grid-cols-[1.4fr_1fr_1fr]">
          <div>
            {/* The logo mark is dark ink on transparent, so it sits on a light plate here. */}
            <span className="inline-flex rounded-2xl bg-paper px-4 py-3 text-ink"><Logo /></span>
            <p className="mt-5 max-w-[32ch] text-paper/70">Furnished co-living and women-only PG homes, with meals included.</p>
          </div>
          <nav aria-label="Residents and owners" className="grid content-start gap-3 text-[15px]">
            <p className="text-paper/50">App</p>
            <a href={`${APP_URL}/resident-login`} className="text-paper/85 transition-colors hover:text-paper">Resident login</a>
            <a href={`${APP_URL}/join`} className="text-paper/85 transition-colors hover:text-paper">Join a home</a>
          </nav>
          <nav aria-label="This page" className="grid content-start gap-3 text-[15px]">
            <p className="text-paper/50">Explore</p>
            <a href="#rooms" className="text-paper/85 transition-colors hover:text-paper">Rooms</a>
            <a href="#included" className="text-paper/85 transition-colors hover:text-paper">What is included</a>
            <a href="#visit" className="text-paper/85 transition-colors hover:text-paper">Book a visit</a>
          </nav>
        </div>
        <div className="mt-20 flex flex-col justify-between gap-3 border-t border-paper/10 pt-8 text-sm text-paper/50 sm:flex-row">
          <p>&copy; Smart Group PGs</p>
          <nav aria-label="Legal" className="flex flex-wrap gap-x-6 gap-y-2">
            <a href="/privacy" className="transition-colors hover:text-paper">Privacy Policy</a>
            <a href="/terms" className="transition-colors hover:text-paper">Terms</a>
            <a href="/delete-account" className="transition-colors hover:text-paper">Delete your account</a>
            <a href="#top" className="transition-colors hover:text-paper">Back to top</a>
          </nav>
        </div>
      </div>
    </footer>
  );
}
