import React from "react";
import { cn } from "@/lib/utils";

const tones = {
  light: "bg-white border-cream-300 text-navy-900",
  cream: "bg-cream-200 border-cream-300 text-navy-900",
  dark: "bg-navy-800 border-white/15 text-white",
  featured: "bg-navy-800 border-2 border-gold-500 text-white",
} as const;

/** Surface: border cream-300, radius 20 (md) to 28 (lg). */
export function Card({ tone = "light", radius = "md", className, children, ...rest }: { tone?: keyof typeof tones; radius?: "md" | "lg"; className?: string; children: React.ReactNode } & React.HTMLAttributes<HTMLDivElement>) {
  return <div {...rest} className={cn("border", radius === "lg" ? "rounded-[28px]" : "rounded-[20px]", tones[tone], className)}>{children}</div>;
}
