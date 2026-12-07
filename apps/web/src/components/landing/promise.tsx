"use client";
import { useEffect, useRef } from "react";
import { animate, motion, useInView, useMotionValue, useReducedMotion, useTransform } from "motion/react";

/** The deposit promise. The number counts up when it scrolls into view (instant for reduced motion). */
export function DepositPromise() {
  const ref = useRef<HTMLDivElement>(null);
  const reduce = useReducedMotion();
  const inView = useInView(ref, { once: true, amount: 0.4 });
  const n = useMotionValue(0);
  const text = useTransform(n, (v) => `${Math.round(v)}%`);

  useEffect(() => {
    if (!inView) return;
    const c = animate(n, 50, { duration: reduce ? 0 : 1.8, ease: [0.16, 1, 0.3, 1] });
    return () => c.stop();
  }, [inView, n, reduce]);

  return (
    <section className="px-3 py-3 md:px-5">
      <div ref={ref} className="relative mx-auto max-w-[1400px] overflow-hidden rounded-[40px] bg-leaf px-6 py-24 text-paper md:px-16 md:py-32">
        <div className="relative grid items-end gap-10 md:grid-cols-[auto_1fr] md:gap-16">
          <motion.p className="text-[38vw] leading-[0.8] font-semibold tracking-[-0.07em] tabular-nums md:text-[260px]" aria-label="50%">
            {text}
          </motion.p>
          <div className="max-w-md pb-2 md:pb-6">
            <p className="text-3xl leading-tight font-semibold tracking-[-0.03em] md:text-5xl">of your deposit comes back.</p>
            <p className="mt-5 text-lg leading-relaxed text-paper/85">
              When you move out, half your security deposit is refunded, however long you stayed. Only unpaid dues are adjusted.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
