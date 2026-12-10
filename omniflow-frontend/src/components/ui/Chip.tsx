import React from "react";
import { cn } from "@/lib/utils";

const tones = {
  gold: "bg-gold-500/15 border-gold-500 text-gold-300",
  goldSolid: "bg-gold-500 border-gold-500 text-navy-900",
  light: "bg-white border-cream-300 text-navy-900",
  muted: "bg-cream-200 border-cream-300 text-ink-600",
} as const;

/** Pill label / eyebrow chip. `dot` adds the small status dot used in the design. */
export function Chip({ tone = "light", dot, className, children }: { tone?: keyof typeof tones; dot?: string; className?: string; children: React.ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5 rounded-full border px-[18px] py-2 text-[15px] font-semibold leading-[22px]", tones[tone], className)}>
      {children}
      {dot ? <span aria-hidden className="size-2 rounded-full" style={{ background: dot }} /> : null}
    </span>
  );
}
