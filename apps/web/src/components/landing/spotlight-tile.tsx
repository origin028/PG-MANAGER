"use client";
import type { PointerEvent, ReactNode } from "react";

/**
 * Feature tile whose surface lights up under the cursor (spotlight card).
 * Position is written to CSS variables directly, so moving the mouse never re-renders React.
 */
export function SpotlightTile({ children }: { children: ReactNode }) {
  function move(e: PointerEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty("--x", `${e.clientX - r.left}px`);
    e.currentTarget.style.setProperty("--y", `${e.clientY - r.top}px`);
  }
  return (
    <div
      onPointerMove={move}
      className="group relative flex h-full min-h-[180px] flex-col justify-between overflow-hidden rounded-[28px] bg-bg p-6 ring-1 ring-ink/5 transition-[transform,box-shadow] duration-500 hover:-translate-y-1 hover:shadow-[0_24px_48px_-28px_rgb(18_19_16/0.35)]"
    >
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 opacity-0 transition-opacity duration-500 group-hover:opacity-100"
        style={{ background: "radial-gradient(260px circle at var(--x, 50%) var(--y, 50%), rgb(47 107 71 / 0.12), transparent 70%)" }}
      />
      <div className="relative flex h-full flex-col justify-between">{children}</div>
    </div>
  );
}
