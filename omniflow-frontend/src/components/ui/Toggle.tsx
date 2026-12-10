"use client";
import React from "react";
import { cn } from "@/lib/utils";

/** Two-option segmented switch (e.g. monthly / yearly) or on/off when given one `options` pair. Controlled. */
export function Toggle<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-full border border-cream-300 bg-white p-1">
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} onClick={() => onChange(o.value)}
          className={cn("rounded-full px-5 py-2 text-small transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold-600", value === o.value ? "bg-navy-900 text-white" : "text-ink-600 hover:text-navy-900")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
