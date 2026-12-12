import Link from "next/link";
import type { ComponentProps } from "react";

/**
 * Radius rule for the whole site: interactive controls are full pills, media and cards are 28px,
 * inputs are 16px. Primary = brand leaf green (the one accent). Outline = quiet secondary.
 */
const base =
  "relative inline-flex h-12 items-center justify-center gap-2 whitespace-nowrap rounded-full px-6 text-[15px] font-medium transition-[transform,background-color,color,box-shadow,border-color] duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] active:scale-[0.97] disabled:pointer-events-none disabled:bg-line disabled:text-ink-3 disabled:border-transparent disabled:shadow-none";
const variants = {
  primary: "bg-leaf text-paper shadow-[0_10px_24px_-12px_rgb(47_107_71/0.7)] hover:bg-leaf-2 hover:shadow-[0_14px_30px_-12px_rgb(47_107_71/0.8)]",
  ink: "bg-ink text-paper hover:bg-ink-2",
  outline: "border border-ink/15 bg-paper/70 text-ink hover:border-ink/30 hover:bg-paper",
};
type Variant = keyof typeof variants;

export function ButtonLink({ variant = "primary", className = "", ...p }: ComponentProps<typeof Link> & { variant?: Variant }) {
  return <Link {...p} className={`${base} ${variants[variant]} ${className}`} />;
}

export function Button({ variant = "primary", className = "", ...p }: ComponentProps<"button"> & { variant?: Variant }) {
  return <button {...p} className={`${base} ${variants[variant]} ${className}`} />;
}
