"use client";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { motion, useScroll, useSpring, useTransform } from "motion/react";
import { Reveal } from "@/components/ui/reveal";
import { PHOTO } from "@/lib/photos";

/** A walk through the building, in the order a visitor sees it. */
const tour = [
  { photo: PHOTO.foyer, caption: "The entrance" },
  { photo: PHOTO.reception, caption: "Reception" },
  { photo: PHOTO.lounge, caption: "The lounge" },
  { photo: PHOTO.lift, caption: "Lift to every floor" },
  { photo: PHOTO.twinRoom, caption: "Twin-sharing room" },
  { photo: PHOTO.bedroom, caption: "Wardrobe and storage" },
  { photo: PHOTO.bathroom, caption: "Attached bathroom" },
  { photo: PHOTO.dining, caption: "Dining hall" },
  { photo: PHOTO.counter, caption: "Serving counter" },
];

/**
 * Desktop: the section pins and vertical scroll walks the strip sideways, with a progress line.
 * Phones and reduced motion: a native swipeable row (no scroll hijack).
 */
export function Inside() {
  const wrap = useRef<HTMLElement>(null);
  const track = useRef<HTMLDivElement>(null);
  const [distance, setDistance] = useState(0);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 1024px) and (prefers-reduced-motion: no-preference)");
    const measure = () => setDistance(desktop.matches && track.current ? Math.max(0, track.current.scrollWidth - window.innerWidth) : 0);
    measure();
    const ro = new ResizeObserver(measure);
    if (track.current) ro.observe(track.current);
    desktop.addEventListener("change", measure);
    return () => { ro.disconnect(); desktop.removeEventListener("change", measure); };
  }, []);

  const { scrollYProgress } = useScroll({ target: wrap, offset: ["start start", "end end"] });
  const x = useTransform(scrollYProgress, (v) => -v * distance);
  const progress = useSpring(scrollYProgress, { stiffness: 120, damping: 30 });

  const pinned = distance > 0;

  return (
    <section id="inside" ref={wrap} className="relative scroll-mt-4" style={{ height: pinned ? `calc(100dvh + ${distance}px)` : undefined }}>
      <div className={pinned ? "sticky top-0 flex h-[100dvh] flex-col justify-center overflow-hidden" : "py-24"}>
        <Reveal className="mx-auto w-full max-w-7xl px-5 md:px-8">
          <h2 className="max-w-[16ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">Take a look inside.</h2>
        </Reveal>
        <motion.div
          ref={track}
          style={pinned ? { x } : undefined}
          className={`mt-10 flex items-start gap-4 px-5 md:gap-6 md:px-8 lg:px-[max(2rem,calc((100vw-80rem)/2+2rem))] ${pinned ? "w-max" : "w-full snap-x snap-mandatory overflow-x-auto pb-4 [scrollbar-width:none]"}`}
        >
          {tour.map(({ photo, caption }) => {
            const ratio = photo.src.width / photo.src.height;
            return (
              <figure key={caption} className="group shrink-0 snap-start">
                <div
                  className="relative h-[52vh] max-h-[520px] min-h-[300px] overflow-hidden rounded-[28px] bg-bg-2"
                  style={{ aspectRatio: String(ratio) }}
                >
                  <Image
                    src={photo.src}
                    alt={photo.alt}
                    fill
                    placeholder="blur"
                    sizes="(min-width: 1024px) 40vw, 80vw"
                    className="object-cover transition-transform duration-[1200ms] ease-[cubic-bezier(0.16,1,0.3,1)] group-hover:scale-[1.04]"
                  />
                </div>
                <figcaption className="mt-3 text-[15px] font-medium text-ink-2">{caption}</figcaption>
              </figure>
            );
          })}
        </motion.div>
        {pinned && (
          <div className="mx-auto mt-8 w-full max-w-7xl px-8" aria-hidden>
            <motion.div style={{ scaleX: progress }} className="h-[2px] origin-left bg-ink" />
          </div>
        )}
      </div>
    </section>
  );
}
