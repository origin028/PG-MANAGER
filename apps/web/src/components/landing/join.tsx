"use client";
import { useRef } from "react";
import { motion, useReducedMotion, useScroll, useSpring } from "motion/react";
import { Bed, IdentificationCard, SealCheck } from "@phosphor-icons/react";
import { Reveal } from "@/components/ui/reveal";

const steps = [
  { icon: IdentificationCard, title: "Upload your ID", line: "Aadhaar and PAN, or a passport, plus a selfie. Straight from your phone." },
  { icon: SealCheck, title: "Get approved", line: "The owner checks your documents in the app and approves you." },
  { icon: Bed, title: "Move in", line: "Your bed, rent, menu and receipts are all in the app from day one." },
];

/**
 * Sticky heading on the left, steps on the right joined by a line that draws itself as you scroll.
 * Stacks on phones; the line is static for reduced motion.
 */
export function Join() {
  const list = useRef<HTMLOListElement>(null);
  const reduce = useReducedMotion();
  const { scrollYProgress } = useScroll({ target: list, offset: ["start 70%", "end 60%"] });
  const draw = useSpring(scrollYProgress, { stiffness: 100, damping: 30 });

  return (
    <section id="join" className="scroll-mt-16 bg-paper py-28 md:py-36">
      <div className="mx-auto grid max-w-7xl gap-14 px-5 md:grid-cols-[1fr_1.1fr] md:gap-20 md:px-8">
        <div className="md:sticky md:top-32 md:self-start">
          <Reveal>
            <h2 className="max-w-[12ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">No paperwork. Just your phone.</h2>
          </Reveal>
        </div>
        <ol ref={list} className="relative grid gap-16 pl-16 md:gap-24">
          <span aria-hidden className="absolute top-2 bottom-2 left-[22px] w-px bg-line" />
          <motion.span
            aria-hidden
            style={{ scaleY: reduce ? 1 : draw }}
            className="absolute top-2 bottom-2 left-[22px] w-px origin-top bg-leaf"
          />
          {steps.map((s, i) => (
            <li key={s.title} className="relative">
              <Reveal delay={i * 0.05}>
                <span className="absolute top-0 -left-16 grid size-11 place-items-center rounded-full bg-leaf-soft text-leaf ring-4 ring-paper">
                  <s.icon size={22} weight="duotone" />
                </span>
                <h3 className="text-3xl font-semibold tracking-[-0.04em] md:text-4xl">{s.title}</h3>
                <p className="mt-3 max-w-[40ch] text-lg leading-relaxed text-ink-3">{s.line}</p>
              </Reveal>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
