import Image from "next/image";
import mark from "@/assets/logo-mark.png";

/** Smart Group PGs lockup: the real logo mark (house + leaves) next to the name, set in the page type. */
export function Logo({ className = "", size = "md" }: { className?: string; size?: "md" | "lg" }) {
  const h = size === "lg" ? 52 : 24;
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <Image src={mark} alt="" aria-hidden height={h} width={Math.round((h * mark.width) / mark.height)} loading="eager" />
      <span className={`${size === "lg" ? "text-4xl md:text-6xl tracking-[-0.045em]" : "text-[16px] tracking-[-0.02em]"} font-semibold whitespace-nowrap`}>
        Smart Group <span className="text-leaf">PGs</span>
      </span>
    </span>
  );
}
