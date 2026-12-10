import React from "react";
import { cn } from "@/lib/utils";

/** `from="customer"` = gold bubble on the start edge, `from="bot"` = navy bubble on the end edge (logical, so it mirrors in LTR). */
export function ChatBubble({ from, className, children }: { from: "customer" | "bot"; className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("flex", from === "customer" ? "justify-start" : "justify-end")}>
      <p dir="auto" className={cn("max-w-[85%] rounded-[18px] px-[18px] py-3 text-body", from === "customer" ? "bg-gold-500 text-navy-900" : "bg-navy-700 text-white", className)}>{children}</p>
    </div>
  );
}
