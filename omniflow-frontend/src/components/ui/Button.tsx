import Link from "next/link";
import React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/** Swift Home button: radius 14, Cairo 17/24 bold. `href` renders a Next <Link>, otherwise a <button>. */
export const buttonStyles = cva(
  "inline-flex items-center justify-center rounded-[14px] font-bold text-[17px] leading-6 text-center transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-400 disabled:opacity-50 disabled:pointer-events-none",
  {
    variants: {
      variant: {
        primary: "bg-gold-500 text-navy-900 hover:bg-gold-400",
        navy: "bg-navy-900 text-gold-400 hover:bg-navy-800",
        ghost: "border-[1.5px] border-white text-white hover:bg-white/10",
        outline: "border border-navy-800 bg-white text-navy-900 hover:bg-cream-100",
        "outline-dark": "border-2 border-navy-900 text-navy-900 hover:bg-navy-900/10",
      },
      size: { md: "px-[26px] py-[13px]", lg: "px-[30px] py-[15px]", block: "w-full px-6 py-3.5" },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

type Props = VariantProps<typeof buttonStyles> & { className?: string; children: React.ReactNode } & (
  | ({ href: string } & Omit<React.ComponentProps<typeof Link>, "href" | "className" | "children">)
  | ({ href?: undefined } & React.ButtonHTMLAttributes<HTMLButtonElement>)
);

export function Button({ variant, size, className, children, ...rest }: Props) {
  const cls = cn(buttonStyles({ variant, size }), className);
  if ("href" in rest && rest.href !== undefined) return <Link {...rest} className={cls}>{children}</Link>;
  const { href: _h, ...btn } = rest as React.ButtonHTMLAttributes<HTMLButtonElement> & { href?: undefined };
  void _h;
  return <button type="button" {...btn} className={cls}>{children}</button>;
}
