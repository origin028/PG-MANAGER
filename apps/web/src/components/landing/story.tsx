"use client";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { Reveal } from "@/components/ui/reveal";
import { PHOTO } from "@/lib/photos";

const chapters = [
  { time: "7:00", title: "Wake up in a clean, bright room.", photo: PHOTO.twinRoom },
  { time: "8:30", title: "Breakfast is already on the table.", photo: PHOTO.dining },
  { time: "19:00", title: "Unwind in the lounge downstairs.", photo: PHOTO.lounge },
  { time: "22:00", title: "Your fingerprint opens the door.", photo: PHOTO.foyer },
  { time: "23:00", title: "Sleep easy.", photo: PHOTO.bedroom },
];

/**
 * A day here, told in scroll. Desktop: the photo pins on the left and crossfades as each line
 * reaches the middle of the screen. Phones: every line carries its own photo.
 */
export function Story() {
  const [active, setActive] = useState(0);
  const refs = useRef<(HTMLDivElement | null)[]>([]);

  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) if (e.isIntersecting) setActive(Number((e.target as HTMLElement).dataset.i));
      },
      { rootMargin: "-45% 0px -45% 0px" },
    );
    refs.current.forEach((el) => el && io.observe(el));
    return () => io.disconnect();
  }, []);

  return (
    <section id="day" className="relative py-28 md:py-36">
      <div className="mx-auto max-w-7xl px-5 md:px-8">
        <Reveal>
          <h2 className="max-w-[14ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">A day at Smart Group.</h2>
        </Reveal>
      </div>
      <div className="mx-auto mt-14 grid max-w-7xl gap-10 px-5 md:grid-cols-2 md:gap-16 md:px-8">
        <div className="sticky top-[12vh] hidden h-[76vh] overflow-hidden rounded-[28px] bg-bg-2 md:block">
          <div className="relative h-full w-full">
          {chapters.map((c, i) => (
            <Image
              key={c.time}
              src={c.photo.src}
              alt={c.photo.alt}
              fill
              placeholder="blur"
              sizes="50vw"
              className={`object-cover transition-[opacity,transform] duration-[900ms] ease-[cubic-bezier(0.16,1,0.3,1)] ${i === active ? "scale-100 opacity-100" : "scale-[1.06] opacity-0"}`}
            />
          ))}
          </div>
          <div className="glass absolute bottom-5 left-5 rounded-full px-4 py-2 font-mono text-sm tabular-nums" aria-hidden>
            {chapters[active].time}
          </div>
        </div>
        <ol>
          {chapters.map((c, i) => (
            <li key={c.time}>
              <div
                ref={(el) => { refs.current[i] = el; }}
                data-i={i}
                className="flex flex-col justify-center py-6 md:min-h-[62vh] md:py-0"
              >
                <div className="relative mb-6 aspect-[4/3] overflow-hidden rounded-[28px] bg-bg-2 md:hidden">
                  <Image src={c.photo.src} alt={c.photo.alt} fill placeholder="blur" sizes="100vw" className="object-cover" />
                </div>
                <p className="font-mono text-sm text-ink-3 tabular-nums">{c.time}</p>
                <p className={`mt-3 text-4xl leading-[1.04] font-semibold tracking-[-0.04em] transition-[color,transform] duration-700 ease-[cubic-bezier(0.16,1,0.3,1)] md:text-6xl ${i === active ? "text-ink md:translate-x-0" : "md:-translate-x-2 md:text-ink/20"}`}>
                  {c.title}
                </p>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
