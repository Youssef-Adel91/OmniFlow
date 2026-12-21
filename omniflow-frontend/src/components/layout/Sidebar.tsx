"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import {
  LayoutDashboard,
  MessageSquare,
  Building2,
  Users,
  Megaphone,
  FileText,
  BookOpen,
  Settings,
  HelpCircle,
  ChevronLeft,
  ChevronRight,
  LogOut,
  Loader2,
  X,
  KanbanSquare,
  Rocket,
} from "lucide-react";
import { useClerk, useUser } from "@clerk/nextjs";
import { cn } from "@/lib/utils";
import { useMobileNav } from "@/store/mobileNavStore";
import { useSidebar, useUnreadCount, useTenant, useTenantStore } from "@/store/tenantStore";
import type { Locale } from "@/i18n/config";
import { fetchPreferences } from "@/lib/api/settings";

// ── Nav item definition ───────────────────────────────────────────────────────

interface NavItem {
  key:   string;
  href:  string;
  icon:  React.ElementType;
  badge?: "unread" | "beta";
}

const PRIMARY_NAV: NavItem[] = [
  { key: "overview",   href: "/dashboard",    icon: LayoutDashboard  },
  { key: "inbox",      href: "/inbox",        icon: MessageSquare, badge: "unread" },
  { key: "properties", href: "/properties",   icon: Building2        },
  { key: "customers",  href: "/customers",    icon: Users            },
  { key: "knowledge",  href: "/knowledge",    icon: BookOpen         },
  { key: "broadcasts", href: "/broadcasts",   icon: Megaphone, badge: "beta" },
  { key: "reports",    href: "/reports",      icon: FileText         },
];

/** Shown only when the sales-closing feature is on for the platform (server flag). */
const PIPELINE_NAV: NavItem = { key: "pipeline", href: "/pipeline", icon: KanbanSquare };

const SECONDARY_NAV: NavItem[] = [
  { key: "readiness", href: "/readiness", icon: Rocket },
  { key: "settings", href: "/settings", icon: Settings },
  { key: "support",  href: "/support",  icon: HelpCircle },
];

// ── Component ─────────────────────────────────────────────────────────────────

interface SidebarProps {
  locale: Locale;
}

export function Sidebar({ locale }: SidebarProps) {
  const t          = useTranslations("nav");
  const pathname   = usePathname();
  const { collapsed: collapsedPref, toggle } = useSidebar();
  const { open: mobileOpen, setOpen: setMobileOpen } = useMobileNav();
  // Below lg the sidebar is an off-canvas drawer and is always shown expanded.
  const [desktop, setDesktop] = useState(true);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const sync = () => setDesktop(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  const collapsed = collapsedPref && desktop;
  const unread     = useUnreadCount();
  const tenant     = useTenant();
  const isRTL      = locale === "ar";
  // ── Auth: Clerk is the single source of truth ────────────────────────────
  const { signOut }  = useClerk();
  const { user }     = useUser();
  const resetTenant  = useTenantStore((s) => s.resetTenantState);
  const [loggingOut, setLoggingOut] = useState(false);
  const [salesOn, setSalesOn] = useState(false);
  useEffect(() => {
    let alive = true;
    fetchPreferences().then((p) => { if (alive) setSalesOn(Boolean(p.features?.sales_closing)); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  const primaryNav = salesOn ? [...PRIMARY_NAV.slice(0, 4), PIPELINE_NAV, ...PRIMARY_NAV.slice(4)] : PRIMARY_NAV;

  const displayName = user?.fullName ?? user?.username ?? "";
  const displayEmail = user?.primaryEmailAddress?.emailAddress ?? "";

  // Strip locale prefix for active matching
  const cleanPath  = pathname.replace(`/${locale}`, "") || "/";

  // Close the drawer after navigating and on Escape.
  useEffect(() => { setMobileOpen(false); }, [pathname, setMobileOpen]);
  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMobileOpen(false); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [mobileOpen, setMobileOpen]);

  const isActive = (href: string) =>
    href === "/"
      ? cleanPath === "/" || cleanPath === "/dashboard"
      : cleanPath.startsWith(href);

  return (
    <>
    {mobileOpen && <div className="fixed inset-0 z-30 bg-navy-950/60 lg:hidden" onClick={() => setMobileOpen(false)} aria-hidden />}
    <aside
      id="dashboard-sidebar"
      className={cn(
        "fixed inset-y-0 z-40 lg:z-30 flex flex-col bg-[var(--sidebar)] transition-all duration-300 ease-in-out",
        collapsed ? "w-[4.5rem]" : "w-64",
        mobileOpen ? "translate-x-0" : (isRTL ? "translate-x-full" : "-translate-x-full"),
        "lg:translate-x-0",
        isRTL ? "right-0 border-l border-l-navy-800" : "left-0 border-r border-r-navy-800"
      )}
    >
      {/* ── Logo / Brand ────────────────────────────────────────────────── */}
      <div className={cn(
        "flex items-center gap-3 px-4 h-16 shrink-0",
        collapsed && "justify-center px-0"
      )}>
        <div className="w-9 h-9 shrink-0 rounded-xl bg-gold-500 flex items-center justify-center text-navy-900 font-extrabold text-sm" aria-hidden>SH</div>
        {!collapsed && (
          <div className="min-w-0 animate-fade-in">
            <p className="text-base font-bold text-white truncate">Swift Home</p>
            {tenant && <p className="text-2xs text-white/60 truncate mt-0.5">{tenant.businessName}</p>}
          </div>
        )}
        <button type="button" onClick={() => setMobileOpen(false)} aria-label={isRTL ? "إغلاق القائمة" : "Close menu"} className="lg:hidden ms-auto text-white/70 hover:text-white p-1">
          <X className="w-5 h-5" aria-hidden />
        </button>
      </div>

      {/* ── Primary Navigation ──────────────────────────────────────────── */}
      <nav className="flex-1 overflow-y-auto scrollbar-hidden sidebar-scroll px-2 py-4 space-y-0.5">
        {primaryNav.map((item) => {
          const active = isActive(item.href);
          const Icon   = item.icon;

          return (
            <Link
              key={item.key}
              href={`/${locale}${item.href}`}
              className={cn(
                "nav-item group relative",
                active && "nav-item-active",
                collapsed && "justify-center px-0 py-3"
              )}
              title={collapsed ? t(item.key as any) : undefined}
            >
              {/* Icon */}
              {collapsed
                ? <Icon className={cn("w-5 h-5 shrink-0", active ? "text-gold-400" : "text-white/70")} strokeWidth={active ? 2.5 : 2} aria-hidden />
                : <span className={cn("w-2 h-2 shrink-0 rounded-full order-last", active ? "bg-gold-400" : "bg-white/40")} aria-hidden />}

              {/* Label */}
              {!collapsed && (
                <span className="flex-1 truncate animate-fade-in">
                  {t(item.key as any)}
                </span>
              )}

              {/* Badge */}
              {item.badge === "unread" && unread > 0 && (
                <span className={cn(
                  "shrink-0 rounded-full text-2xs font-bold leading-none px-1.5 py-0.5",
                  "bg-gold-500 text-navy-900",
                  collapsed && "absolute top-1 right-1 min-w-[1rem] text-center"
                )}>
                  {unread > 99 ? "99+" : unread}
                </span>
              )}
              {item.badge === "beta" && !collapsed && (
                <span className="badge badge-gold text-2xs py-0 px-1.5">
                  Beta
                </span>
              )}

              {/* Tooltip for collapsed mode */}
              {collapsed && (
                <div className={cn(
                  "absolute z-50 hidden group-hover:flex",
                  "items-center px-3 py-1.5 rounded-[var(--radius-sm)]",
                  "bg-navy-900 text-cream-100 text-xs whitespace-nowrap shadow-lg",
                  "pointer-events-none",
                  isRTL ? "right-full mr-3" : "left-full ml-3"
                )}>
                  {t(item.key as any)}
                </div>
              )}
            </Link>
          );
        })}

        {/* Divider */}
        <div className="my-3 border-t border-navy-800" />

        {/* Secondary nav */}
        {SECONDARY_NAV.map((item) => {
          const active = isActive(item.href);
          const Icon   = item.icon;

          return (
            <Link
              key={item.key}
              href={`/${locale}${item.href}`}
              className={cn(
                "nav-item group relative",
                active && "nav-item-active",
                collapsed && "justify-center px-0 py-3"
              )}
              title={collapsed ? t(item.key as any) : undefined}
            >
              {collapsed
                ? <Icon className={cn("w-5 h-5 shrink-0", active ? "text-gold-400" : "text-white/70")} strokeWidth={active ? 2.5 : 2} aria-hidden />
                : <span className={cn("w-2 h-2 shrink-0 rounded-full order-last", active ? "bg-gold-400" : "bg-white/40")} aria-hidden />}
              {!collapsed && (
                <span className="flex-1 truncate animate-fade-in">
                  {t(item.key as any)}
                </span>
              )}
            </Link>
          );
        })}
      </nav>

      {/* ── Footer ───────────────────────────────────────────────────────── */}
      <div className="shrink-0 px-2 pb-4 space-y-1">

        {!collapsed && (displayName || displayEmail) && (
          <div className="mx-1 px-3 py-3 rounded-[var(--radius)] bg-navy-800 mb-2 flex items-center gap-3">
            <span className="w-9 h-9 shrink-0 rounded-full bg-cream-200 text-gold-600 font-bold flex items-center justify-center" aria-hidden>
              {(displayName || displayEmail).trim().charAt(0).toUpperCase()}
            </span>
            <div className="min-w-0">
              {displayName && <p className="text-xs font-semibold text-white truncate">{displayName}</p>}
              {displayEmail && <p className="text-2xs text-white/60 truncate mt-0.5">{displayEmail}</p>}
            </div>
          </div>
        )}

        {/* Logout button — Clerk sign-out (clears the Clerk session cookie) */}
        <button
          id="sidebar-logout-btn"
          onClick={async () => {
            setLoggingOut(true);
            try {
              // Drop cached tenant metadata before the session goes away
              resetTenant();
              await signOut({ redirectUrl: `/${locale}/sign-in` });
            } finally {
              setLoggingOut(false);
            }
          }}
          disabled={loggingOut}
          aria-label={isRTL ? "تسجيل الخروج" : "Sign out"}
          className={cn(
            "w-full flex items-center gap-2 px-3 py-2 rounded-[var(--radius-sm)]",
            "text-white/70 hover:text-danger hover:bg-danger/10",
            "transition-colors duration-150 text-xs font-medium",
            "disabled:opacity-50 disabled:cursor-not-allowed",
            collapsed && "justify-center"
          )}
          title={collapsed ? (isRTL ? "تسجيل الخروج" : "Sign out") : undefined}
        >
          {loggingOut
            ? <Loader2 className="w-4 h-4 animate-spin" />
            : <LogOut className="w-4 h-4 shrink-0" />
          }
          {!collapsed && (
            <span className="animate-fade-in">
              {isRTL ? "تسجيل الخروج" : "Sign out"}
            </span>
          )}
        </button>

        {/* Collapse toggle (desktop only) */}
        <button
          onClick={toggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className={cn(
            "hidden lg:flex w-full items-center gap-2 px-3 py-2 rounded-[var(--radius-sm)]",
            "text-white/70 hover:text-white hover:bg-navy-800",
            "transition-colors duration-150 text-xs font-medium",
            collapsed && "justify-center"
          )}
        >
          {isRTL ? (
            collapsed ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />
          ) : (
            collapsed ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />
          )}
          {!collapsed && <span className="animate-fade-in">طيّ القائمة</span>}
        </button>

        {/* Tier badge */}
        {!collapsed && (
          <div className="mt-2 mx-1 px-3 py-2 rounded-[var(--radius)] bg-navy-800 animate-fade-in">
            <p className="text-2xs text-white/60">الباقة الحالية</p>
            <p className="text-xs font-semibold text-gradient-gold capitalize mt-0.5">
              {tenant?.tier ?? "professional"}
            </p>
          </div>
        )}
      </div>
    </aside>
    </>
  );
}
