"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { AnimatePresence, motion, useMotionValueEvent, useReducedMotion, useScroll } from "motion/react";
import { List, X } from "@phosphor-icons/react";
import { Logo } from "@/components/ui/brand";
import { APP_URL } from "@/lib/config";

const links = [
  { href: "#inside", label: "Inside" },
  { href: "#rooms", label: "Rooms" },
  { href: "#included", label: "Included" },
  { href: "#join", label: "Joining" },
  { href: "#faq", label: "FAQ" },
];

/**
 * Floating bar that turns frosted once the page scrolls. Hides while scrolling down and returns
 * on the slightest scroll up, so it never sits over what is being read. Phones get a full menu.
 */
export function Nav() {
  const reduce = useReducedMotion();
  const { scrollY } = useScroll();
  const [hidden, setHidden] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useMotionValueEvent(scrollY, "change", (y) => {
    const prev = scrollY.getPrevious() ?? 0;
    setScrolled(y > 24);
    if (y > 400 && y > prev + 4) setHidden(true);
    else if (y < prev - 4 || y <= 400) setHidden(false);
  });

  useEffect(() => {
    if (!open) return;
    document.body.style.overflow = "hidden";
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => { document.body.style.overflow = ""; window.removeEventListener("keydown", onKey); };
  }, [open]);

  return (
    <>
      <motion.header
        className="fixed inset-x-0 top-3 z-40 px-3"
        animate={{ y: hidden && !open ? -96 : 0 }}
        initial={reduce ? false : { y: -96 }}
        transition={{ type: "spring", stiffness: 260, damping: 32 }}
      >
        <nav
          aria-label="Main"
          className={`mx-auto flex h-14 max-w-6xl items-center justify-between rounded-full pr-2 pl-5 transition-[background-color,box-shadow,border-color] duration-500 ${scrolled || open ? "glass" : "border border-transparent"}`}
        >
          <Link href="/" aria-label="Smart Group PGs home" onClick={() => setOpen(false)}><Logo /></Link>
          <ul className="hidden items-center gap-1 text-[14px] text-ink-2 lg:flex">
            {links.map((l) => (
              <li key={l.href}>
                <a href={l.href} className="rounded-full px-3.5 py-2 transition-colors hover:bg-ink/5 hover:text-ink">{l.label}</a>
              </li>
            ))}
          </ul>
          <div className="flex items-center gap-1">
            <a href={`${APP_URL}/welcome`} className="hidden rounded-full px-4 py-2 text-[14px] text-ink-2 transition-colors hover:bg-ink/5 hover:text-ink sm:inline">Sign in</a>
            <a href="#visit" className="hidden h-10 items-center rounded-full bg-leaf px-5 text-[14px] font-medium text-paper transition-[transform,background-color] hover:bg-leaf-2 active:scale-[0.97] sm:inline-flex">
              Book a visit
            </a>
            <button
              type="button"
              aria-label={open ? "Close menu" : "Open menu"}
              aria-expanded={open}
              aria-controls="mobile-menu"
              onClick={() => setOpen((v) => !v)}
              className="ml-1 grid size-10 place-items-center rounded-full bg-ink text-paper transition-transform active:scale-95 lg:hidden"
            >
              {open ? <X size={18} weight="bold" /> : <List size={18} weight="bold" />}
            </button>
          </div>
        </nav>
      </motion.header>

      {/* Sits under the bar (z 35 < nav 40) so the close button stays reachable. */}
      <AnimatePresence>
        {open && (
          <motion.div
            id="mobile-menu"
            className="fixed inset-0 z-[35] flex flex-col bg-bg/95 px-6 pt-24 pb-10 backdrop-blur-xl lg:hidden"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.25 }}
          >
            <ul className="grid gap-1">
              {links.map((l, i) => (
                <motion.li
                  key={l.href}
                  initial={reduce ? false : { opacity: 0, y: 18 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.05 + i * 0.05, type: "spring", stiffness: 200, damping: 24 }}
                >
                  <a href={l.href} onClick={() => setOpen(false)} className="block py-2.5 text-4xl font-semibold tracking-[-0.04em]">{l.label}</a>
                </motion.li>
              ))}
            </ul>
            <div className="mt-auto grid gap-3">
              <a href="#visit" onClick={() => setOpen(false)} className="inline-flex items-center justify-center rounded-full bg-leaf py-3.5 text-[16px] font-medium text-paper">Book a visit</a>
              <a href={`${APP_URL}/welcome`} className="inline-flex items-center justify-center rounded-full border border-ink/15 py-3.5 text-[16px] font-medium">Sign in</a>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}
