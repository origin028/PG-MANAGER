"use client";
import { useId, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { Plus } from "@phosphor-icons/react";
import { Reveal } from "@/components/ui/reveal";

const faqs = [
  { q: "What does the monthly rent include?", a: "Your furnished bed, meals from the weekly menu, housekeeping and fingerprint entry. There are no separate charges for these." },
  { q: "How much of my deposit do I get back?", a: "50% of your security deposit is refunded when you move out, however long you stay. Any unpaid rent is adjusted from it." },
  { q: "Which documents do I need?", a: "Aadhaar and PAN, or a passport, plus a selfie. You upload them from your phone. No photocopies." },
  { q: "Are there women-only homes?", a: "Yes. Some of our homes are only for women. Ask for one when you book a visit." },
  { q: "How do I pay rent?", a: "By UPI, through the resident app. Your receipts are saved there too." },
];

function Item({ q, a, open, onToggle }: { q: string; a: string; open: boolean; onToggle: () => void }) {
  const id = useId();
  const reduce = useReducedMotion();
  return (
    <div className={`rounded-[24px] transition-colors duration-300 ${open ? "bg-paper" : "bg-paper/60 hover:bg-paper"}`}>
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={onToggle}
          className="flex w-full items-center justify-between gap-6 px-6 py-5 text-left text-lg font-semibold tracking-tight"
        >
          {q}
          <span className={`grid size-9 shrink-0 place-items-center rounded-full transition-[transform,background-color,color] duration-500 ease-[cubic-bezier(0.16,1,0.3,1)] ${open ? "rotate-45 bg-leaf text-paper" : "bg-bg"}`}>
            <Plus size={16} weight="bold" />
          </span>
        </button>
      </h3>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            id={id}
            role="region"
            initial={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
            animate={reduce ? { opacity: 1 } : { height: "auto", opacity: 1 }}
            exit={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
            transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
            className="overflow-hidden"
          >
            <p className="max-w-[60ch] px-6 pb-6 leading-relaxed text-ink-2">{a}</p>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/** Heading left, accordion right (the right column is the interactive list, not filler text). */
export function Faq() {
  const [open, setOpen] = useState<number | null>(0);
  return (
    <section id="faq" className="mx-auto grid max-w-7xl scroll-mt-16 gap-12 px-5 py-28 md:grid-cols-[0.8fr_1.2fr] md:px-8 md:py-36">
      <Reveal>
        <h2 className="max-w-[10ch] text-5xl leading-[0.95] font-semibold tracking-[-0.05em] md:text-7xl">Questions, answered.</h2>
      </Reveal>
      <div className="grid content-start gap-3">
        {faqs.map((f, i) => (
          <Reveal key={f.q} delay={i * 0.05}>
            <Item {...f} open={open === i} onToggle={() => setOpen(open === i ? null : i)} />
          </Reveal>
        ))}
      </div>
    </section>
  );
}
