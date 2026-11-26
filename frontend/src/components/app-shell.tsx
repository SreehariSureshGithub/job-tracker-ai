"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Activity, BriefcaseBusiness, ClipboardCheck, LayoutDashboard, Plus } from "lucide-react";

import { AccountChip, MobileAccountButton } from "@/components/account-menu";
import { ActivityButton, ActivityRail, useRailState } from "@/components/activity-feed";
import { AddApplicationProvider, useAddApplication } from "@/components/add-application";
import { DemoBanner } from "@/components/demo-banner";
import { NotificationsBell } from "@/components/notifications-bell";
import { SyncNotice, SyncStatus } from "@/components/sync-bar";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { cn } from "@/lib/utils";

// Sidebar (laptop). Settings lives in the account menu, Activity in the rail / slide-over.
const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, key: "D" },
  { href: "/applications", label: "Applications", icon: BriefcaseBusiness, key: "A" },
  { href: "/review", label: "Needs review", icon: ClipboardCheck, key: "R" },
];
// Bottom nav (phone): Activity gets its own tab there.
const TABS = [...NAV, { href: "/activity", label: "Activity", icon: Activity, key: "V" }];

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

/** Number of open review items, refreshed whenever something may have changed it. */
function useReviewCount(): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    api<{ open: number }>("/review/count")
      .then((r) => setN(r.open))
      .catch(() => {});
    const on = () => {
      api<{ open: number }>("/review/count")
        .then((r) => setN(r.open))
        .catch(() => {});
    };
    window.addEventListener(REVIEW_CHANGED, on);
    return () => window.removeEventListener(REVIEW_CHANGED, on);
  }, []);
  return n;
}

function CountBadge({ n, className }: { n: number; className?: string }) {
  if (!n) return null;
  return (
    <span className={cn("rounded-full bg-primary px-1.5 text-[10px] font-semibold leading-[18px] text-primary-foreground tabular-nums", className)} aria-label={`${n} open`}>
      {n > 99 ? "99+" : n}
    </span>
  );
}

function SidebarNav({ reviewCount }: { reviewCount: number }) {
  const pathname = usePathname();
  return (
    <>
      {NAV.map(({ href, label, icon: Icon, key }) => {
        const active = isActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "group flex h-8 items-center gap-2.5 rounded-md px-2 text-[13px] text-sidebar-foreground/80 transition-colors hover:bg-sidebar-accent hover:text-sidebar-foreground",
              active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
            )}
          >
            <Icon className={cn("size-4", active ? "text-primary" : "text-muted-foreground")} />
            <span className="flex-1">{label}</span>
            {href === "/review" && reviewCount > 0 ? (
              <CountBadge n={reviewCount} />
            ) : (
              <kbd className="hidden text-[10px] text-muted-foreground group-hover:inline">G {key}</kbd>
            )}
          </Link>
        );
      })}
    </>
  );
}

function BottomTabs({ reviewCount, onAdd }: { reviewCount: number; onAdd: () => void }) {
  const pathname = usePathname();
  const tabs = TABS.map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn("flex min-h-14 flex-col items-center justify-center gap-0.5 px-1 text-[11px] text-muted-foreground", active && "font-medium text-primary")}
          >
            <span className="relative">
              <Icon className="size-5" />
              {href === "/review" && <CountBadge n={reviewCount} className="absolute -top-2 left-3" />}
            </span>
            <span className="max-w-full truncate">{label === "Needs review" ? "Review" : label}</span>
          </Link>
        );
  });
  const add = (
    <button key="add" type="button" onClick={onAdd} aria-label="New application" className="flex min-h-14 items-center justify-center">
      <span className="inline-flex size-10 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-md">
        <Plus className="size-5" />
      </span>
    </button>
  );
  return <>{[...tabs.slice(0, 2), add, ...tabs.slice(2)]}</>;
}

/** Keyboard: `/` search, `n` add, `g` then d / a / r / v / s to go somewhere (like a desktop app). */
function useGlobalShortcuts() {
  const router = useRouter();
  const { open } = useAddApplication();
  useEffect(() => {
    let gAt = 0;
    const go: Record<string, string> = { d: "/", a: "/applications", r: "/review", v: "/activity", s: "/settings", b: "/applications?view=board" };
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (document.querySelector('[role="dialog"]')) return;
      const k = e.key.toLowerCase();
      if (Date.now() - gAt < 1200 && go[k]) {
        e.preventDefault();
        gAt = 0;
        router.push(go[k]);
        return;
      }
      if (k === "g") {
        gAt = Date.now();
      } else if (e.key === "/") {
        e.preventDefault();
        const el = document.querySelector<HTMLInputElement>("[data-search-input]");
        if (el) el.focus();
        else router.push("/applications?focus=search");
      } else if (k === "n") {
        e.preventDefault();
        open();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router, open]);
}

function Shell({ children }: { children: React.ReactNode }) {
  const { open } = useAddApplication();
  const reviewCount = useReviewCount();
  const [railOpen, toggleRail] = useRailState();
  useGlobalShortcuts();

  return (
    <div className="flex min-h-dvh">
      {/* Laptop: tight fixed sidebar */}
      <aside className="sticky top-0 hidden h-dvh w-56 shrink-0 flex-col border-r bg-sidebar px-2.5 py-3 text-sidebar-foreground md:flex">
        <div className="flex items-center gap-2 px-2 pb-3">
          <span className="inline-flex size-6 items-center justify-center rounded-md bg-primary text-[11px] font-bold text-primary-foreground">JT</span>
          <span className="text-sm font-semibold tracking-tight">Job Tracker</span>
        </div>
        <button
          type="button"
          onClick={open}
          className="mb-3 flex h-8 items-center gap-2 rounded-md bg-primary px-2.5 text-[13px] font-medium text-primary-foreground shadow-sm transition-opacity hover:opacity-90"
        >
          <Plus className="size-4" /> New application
          <kbd className="ml-auto rounded bg-primary-foreground/20 px-1.5 text-[10px]">N</kbd>
        </button>
        <nav className="grid gap-0.5" aria-label="Main">
          <Suspense fallback={null}>
            <SidebarNav reviewCount={reviewCount} />
          </Suspense>
        </nav>
        <div className="mt-auto border-t pt-2">
          <AccountChip />
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <DemoBanner />
        {/* Top bar: sync on the left, activity + notifications floating right; on phones also brand + avatar */}
        <header className="sticky top-0 z-30 flex h-14 items-center gap-1 border-b bg-background/85 px-2 backdrop-blur-md md:h-12 md:px-4">
          <span className="flex items-center gap-2 pl-2 md:hidden">
            <span className="inline-flex size-6 items-center justify-center rounded-md bg-primary text-[11px] font-bold text-primary-foreground">JT</span>
            <span className="text-sm font-semibold tracking-tight">Job Tracker</span>
          </span>
          <div className="ml-auto flex items-center gap-0.5 md:ml-0 md:flex-1">
            <SyncStatus />
          </div>
          <div className="flex items-center gap-0.5">
            <ActivityButton railOpen={railOpen} onToggleRail={toggleRail} />
            <NotificationsBell />
            <span className="md:hidden">
              <MobileAccountButton />
            </span>
          </div>
        </header>
        <SyncNotice />
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 pb-28 pt-5 md:px-6 md:pb-10 md:pt-6">{children}</main>
      </div>

      <ActivityRail open={railOpen} onToggle={toggleRail} />

      {/* Phone: bottom tabs */}
      <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden">
        <Suspense fallback={null}>
          <BottomTabs reviewCount={reviewCount} onAdd={open} />
        </Suspense>
      </nav>

    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <AddApplicationProvider>
      <Shell>{children}</Shell>
    </AddApplicationProvider>
  );
}
