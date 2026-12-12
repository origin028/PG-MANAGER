"use client";
import Image from "next/image";
import type { PointerEvent } from "react";
import { motion, useMotionValue, useReducedMotion, useSpring, useTransform } from "motion/react";
import { ArrowUpRight } from "@phosphor-icons/react";
import { Reveal } from "@/components/ui/reveal";
import { PHOTO, type Photo } from "@/lib/photos";

const rooms: { title: string; line: string; photo: Photo }[] = [
  { title: "Co-living", line: "Sharing rooms for students and working professionals.", photo: PHOTO.bedroom },
  { title: "Women only", line: "Dedicated homes where every resident is a woman.", photo: PHOTO.twinRoom },
];

/** A card that tilts toward the pointer, with a soft light sweep. Mouse only; still for reduced motion. */
function TiltCard({ title, line, photo, index }: (typeof rooms)[number] & { index: number }) {
  const reduce = useReducedMotion();
  const mx = useMotionValue(0);
  const my = useMotionValue(0);
  const rx = useSpring(useTransform(my, [-0.5, 0.5], [6, -6]), { stiffness: 150, damping: 18 });
  const ry = useSpring(useTransform(mx, [-0.5, 0.5], [-8, 8]), { stiffness: 150, damping: 18 });
  const glare = useTransform(mx, [-0.5, 0.5], ["10%", "90%"]);

  function move(e: PointerEvent<HTMLAnchorElement>) {
    if (reduce || e.pointerType !== "mouse") return;
    const r = e.currentTarget.getBoundingClientRect();
    mx.set((e.clientX - r.left) / r.width - 0.5);
    my.set((e.clientY - r.top) / r.height - 0.5);
  }
  function leave() { mx.set(0); my.set(0); }

  return (
    <Reveal delay={index * 0.12} className="[perspective:1400px]">
      <motion.a
        href="#visit"
        onPointerMove={move}
        onPointerLeave={leave}
        style={{ rotateX: rx, rotateY: ry, transformStyle: "preserve-3d" }}
        className="motion-safe-3d group block rounded-[32px] bg-paper p-3 shadow-[0_40px_80px_-40px_rgb(18_19_16/0.35)] ring-1 ring-ink/5"
      >
        <div className="relative aspect-[4/3] overflow-hidden rounded-[24px] bg-bg-2">
          <Image
            src={photo.src}
            alt={photo.alt}
            fill
            placeholder="blur"
            sizes="(min-width: 768px) 45vw, 100vw"
            className="object-cover transition-transform duration-[1200ms] ease-[cubic-bezier(0.16,1,0.3,1)] group-hover:scale-[1.05]"
          />
          <motion.div
            aria-hidden
            style={{ left: glare }}
            className="pointer-events-none absolute -top-1/2 h-[200%] w-1/4 -translate-x-1/2 rotate-12 bg-white/25 opacity-0 blur-2xl transition-opacity duration-500 group-hover:opacity-100"
          />
        </div>
        <div className="flex items-end justify-between gap-6 px-3 pt-6 pb-3" style={{ transform: "translateZ(30px)" }}>
          <div>
            <h3 className="text-3xl font-semibold tracking-[-0.04em]">{title}</h3>
            <p className="mt-1.5 max-w-[34ch] text-[15px] leading-relaxed text-ink-3">{line}</p>
          </div>
          <span aria-hidden className="grid size-12 shrink-0 place-items-center rounded-full bg-leaf text-paper transition-[transform,background-color] duration-500 group-hover:rotate-45 group-hover:bg-leaf-2">
            <ArrowUpRight size={20} weight="bold" />
          </span>
        </div>
      </motion.a>
    </Reveal>
  );
}

export function Rooms() {
  return (
    <section id="rooms" className="mx-auto max-w-7xl scroll-mt-16 px-5 py-28 md:px-8 md:py-36">
      <Reveal>
        <h2 className="max-w-[14ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">Pick your kind of home.</h2>
      </Reveal>
      <div className="mt-14 grid gap-6 md:grid-cols-2 md:gap-8">
        {rooms.map((r, i) => <TiltCard key={r.title} {...r} index={i} />)}
      </div>
    </section>
  );
}
