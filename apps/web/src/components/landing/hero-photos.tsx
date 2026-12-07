"use client";
import Image from "next/image";
import type { PointerEvent } from "react";
import { motion, useMotionValue, useReducedMotion, useSpring, useTransform, type MotionValue } from "motion/react";
import { PHOTO, type Photo } from "@/lib/photos";

const ease = [0.16, 1, 0.3, 1] as const;

/** One photo layer. Depth sets how far it drifts with the pointer (nearer layers move more). */
function Layer({ photo, depth, px, py, className, delay, sizes, eager }: {
  photo: Photo; depth: number; px: MotionValue<number>; py: MotionValue<number>;
  className: string; delay: number; sizes: string; eager?: boolean;
}) {
  const reduce = useReducedMotion();
  const x = useTransform(px, (v) => v * depth);
  const y = useTransform(py, (v) => v * depth);
  return (
    <motion.div style={{ x, y }} className={`absolute ${className}`}>
      <motion.div
        className="relative h-full w-full overflow-hidden rounded-[28px] bg-bg-2 shadow-[0_30px_60px_-30px_rgb(18_19_16/0.45)]"
        initial={reduce ? false : { clipPath: "inset(100% 0% 0% 0% round 28px)", scale: 1.08 }}
        animate={{ clipPath: "inset(0% 0% 0% 0% round 28px)", scale: 1 }}
        transition={{ duration: 1.3, delay, ease }}
      >
        <Image
          src={photo.src}
          alt={photo.alt}
          fill
          sizes={sizes}
          placeholder="blur"
          className="object-cover"
          {...(eager ? { loading: "eager" as const, fetchPriority: "high" as const } : {})}
        />
      </motion.div>
    </motion.div>
  );
}

/**
 * Three real photos stacked in depth: the building, a room, the dining hall.
 * They unmask on load, then follow the pointer with a soft spring (mouse only, off for reduced motion).
 */
export function HeroPhotos() {
  const reduce = useReducedMotion();
  const mx = useMotionValue(0);
  const my = useMotionValue(0);
  const px = useSpring(mx, { stiffness: 90, damping: 20 });
  const py = useSpring(my, { stiffness: 90, damping: 20 });

  function move(e: PointerEvent<HTMLDivElement>) {
    if (reduce || e.pointerType !== "mouse") return;
    const r = e.currentTarget.getBoundingClientRect();
    mx.set(((e.clientX - r.left) / r.width - 0.5) * 2);
    my.set(((e.clientY - r.top) / r.height - 0.5) * 2);
  }
  function leave() { mx.set(0); my.set(0); }

  return (
    <div
      onPointerMove={move}
      onPointerLeave={leave}
      className="relative mx-auto aspect-[5/6] w-full max-w-[560px] lg:max-h-[80dvh]"
    >
      <Layer photo={PHOTO.building} depth={-8} px={px} py={py} delay={0.15} eager
        className="inset-y-0 left-[18%] right-[6%]" sizes="(min-width: 1024px) 34vw, 70vw" />
      <Layer photo={PHOTO.twinRoom} depth={16} px={px} py={py} delay={0.45}
        className="bottom-[6%] left-0 h-[44%] w-[40%]" sizes="(min-width: 1024px) 16vw, 36vw" />
      <Layer photo={PHOTO.dining} depth={24} px={px} py={py} delay={0.6}
        className="top-[8%] right-0 h-[24%] w-[46%]" sizes="(min-width: 1024px) 18vw, 40vw" />
    </div>
  );
}
