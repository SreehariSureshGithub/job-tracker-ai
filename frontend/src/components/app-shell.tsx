"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { BriefcaseBusiness, ClipboardCheck, History, LayoutDashboard, Menu, Plus } from "lucide-react";

import { AccountChip, MobileAccountButton } from "@/components/account-menu";
import { ActivityButton, ActivityPanel, type PanelPhase } from "@/components/activity-feed";
import { AddApplicationProvider, useAddApplication } from "@/components/add-application";
import { DemoBanner } from "@/components/demo-banner";
import { NotificationsBell } from "@/components/notifications-bell";
import { useSettings } from "@/components/settings-context";
import { SettingsProvider } from "@/components/settings-dialog";
import { SyncNotice, SyncStatus } from "@/components/sync-bar";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { useMedia } from "@/lib/use-media";
import { useStoredFlag } from "@/lib/use-stored-flag";
import { cn } from "@/lib/utils";

// Sidebar (laptop). Settings is a window opened from the account menu; Activity is the slide-in panel.
const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, key: "D" },
  { href: "/applications", label: "Applications", icon: BriefcaseBusiness, key: "A" },
  { href: "/review", label: "Needs review", icon: ClipboardCheck, key: "R" },
];
// Bottom nav (phone): Activity gets its own tab there.
const TABS = [...NAV, { href: "/activity", label: "Activity", icon: History, key: "V" }];

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

/** Number of open review items, refreshed whenever something may have changed it. */
function useReviewCount(): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    const load = () =>
      api<{ open: number }>("/review/count")
        .then((r) => setN(r.open))
        .catch(() => {});
    load();
    window.addEventListener(REVIEW_CHANGED, load);
    return () => window.removeEventListener(REVIEW_CHANGED, load);
  }, []);
  return n;
}

function CountBadge({ n, className }: { n: number; className?: string }) {
  if (!n) return null;
  return (
    <span
      className={cn("rounded-full bg-primary px-1.5 text-[0.625rem] font-semibold leading-[1.125rem] text-primary-foreground tabular-nums", className)}
      aria-label={`${n} open`}
    >
      {n > 99 ? "99+" : n}
    </span>
  );
}

// One shared geometry: in the 4rem rail every icon sits centred (padding-left 1rem inside a 3rem row); expanded, the
// row's padding shrinks so the icon slides left into place while its label fades in beside it.
const ROW = "relative flex h-9 w-full items-center rounded-md transition-[padding,background-color] duration-200 ease-out";
const PAD = (collapsed: boolean) => (collapsed ? "pl-4" : "pl-2.5");
const LABEL = (collapsed: boolean) =>
  cn("ml-3 truncate whitespace-nowrap transition-[opacity,transform] duration-200 ease-out", collapsed && "pointer-events-none -translate-x-1.5 opacity-0");

function SidebarNav({ reviewCount, collapsed }: { reviewCount: number; collapsed: boolean }) {
  const pathname = usePathname();
  return (
    <>
      {NAV.map(({ href, label, icon: Icon, key }) => {
        const active = isActive(pathname, href);
        const badge = href === "/review" ? reviewCount : 0;
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            aria-label={collapsed ? (badge ? `${label}, ${badge} open` : label) : undefined}
            data-tip={badge ? `${label} (${badge})` : label}
            className={cn(
              ROW,
              PAD(collapsed),
              "group text-[0.8125rem] text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-foreground",
              active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
            )}
          >
            <span className="relative shrink-0">
              <Icon className={cn("size-4", active ? "text-primary" : "text-muted-foreground")} />
              {collapsed && badge > 0 && <span className="absolute -right-1 -top-1 size-2 rounded-full bg-primary ring-2 ring-sidebar" />}
            </span>
            <span className={cn(LABEL(collapsed), "flex-1")}>{label}</span>
            {!collapsed &&
              (badge > 0 ? (
                <CountBadge n={badge} className="mr-1.5" />
              ) : (
                <kbd className="mr-1.5 hidden text-[0.625rem] text-muted-foreground group-hover:inline">G {key}</kbd>
              ))}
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
        className={cn("flex min-h-14 flex-col items-center justify-center gap-0.5 px-0.5 text-[0.625rem] tracking-tight text-muted-foreground", active && "font-medium text-primary")}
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

/** Keyboard: `/` search, `n` add, `g` then d / a / r / v / s / b to go somewhere (like a desktop app). */
function useGlobalShortcuts(openActivity: () => void) {
  const router = useRouter();
  const { open } = useAddApplication();
  const settings = useSettings();
  useEffect(() => {
    let gAt = 0;
    const go: Record<string, string> = { d: "/", a: "/applications", r: "/review", b: "/applications?view=board" };
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (document.querySelector('[role="dialog"]')) return;
      const k = e.key.toLowerCase();
      if (Date.now() - gAt < 1200 && (go[k] || k === "s" || k === "v")) {
        e.preventDefault();
        gAt = 0;
        if (k === "s") settings.open("account");
        else if (k === "v") {
          if (window.matchMedia("(min-width: 48rem)").matches) openActivity();
          else router.push("/activity");
        } else router.push(go[k]);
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
  }, [router, open, settings, openActivity]);
}

function Shell({ children }: { children: React.ReactNode }) {
  const { open } = useAddApplication();
  const reviewCount = useReviewCount();
  const [savedCollapsed, setSavedCollapsed] = useStoredFlag("jt.sidebarCollapsed", false);
  const docked = useMedia("(min-width: 1440px)", true);
  const [phase, setPhase] = useState<PanelPhase>("closed");
  // While the docked activity panel is open the sidebar folds to the rail so the page keeps its room. That is a
  // temporary state, never written to the saved preference; the menu button can still expand it meanwhile.
  const [peek, setPeek] = useState(false);
  const forced = docked && phase === "open";
  const collapsed = forced ? !peek : savedCollapsed;
  const toggleSidebar = () => (forced ? setPeek((v) => !v) : setSavedCollapsed(!savedCollapsed));
  const [from, setFrom] = useState<DOMRect | null>(null);
  const asideRef = useRef<HTMLElement>(null);
  const [tip, setTip] = useState<{ text: string; x: number; y: number } | null>(null);
  // Rail tooltips: one fixed-position label (the sidebar clips its overflow), shown on hover AND keyboard focus.
  const showTip = (target: EventTarget | null) => {
    const el = (target as HTMLElement | null)?.closest<HTMLElement>("[data-tip]");
    if (!el || !asideRef.current?.contains(el)) return setTip(null);
    const r = el.getBoundingClientRect();
    setTip({ text: el.dataset.tip ?? "", x: r.right + 10, y: r.top + r.height / 2 });
  };

  // No sidebar animation on first paint (the remembered state is applied straight away).
  useEffect(() => {
    const id = requestAnimationFrame(() => asideRef.current?.setAttribute("data-animate", ""));
    return () => cancelAnimationFrame(id);
  }, []);

  const openActivity = useCallback(() => {
    const icon = document.querySelector("[data-activity-button-icon]");
    setFrom(icon ? icon.getBoundingClientRect() : null);
    setPeek(false);
    setPhase("open");
  }, []);
  const closeActivity = useCallback(() => setPhase((p) => (p === "open" ? "closing" : p)), []);
  const closed = useCallback(() => setPhase("closed"), []);
  useGlobalShortcuts(openActivity);

  return (
    <div className="flex min-h-dvh">
      {/* Laptop: a sidebar that folds into a 4rem icon rail (remembered), pushing the content rather than covering it */}
      <aside
        ref={asideRef}
        data-collapsed={collapsed || undefined}
        onPointerOver={(e) => collapsed && e.pointerType === "mouse" && showTip(e.target)}
        onPointerLeave={() => setTip(null)}
        onFocus={(e) => collapsed && e.target.matches(":focus-visible") && showTip(e.target)}
        onBlur={() => setTip(null)}
        onClick={() => setTip(null)}
        className={cn(
          "app-sidebar sticky top-0 hidden h-dvh shrink-0 flex-col overflow-hidden border-r bg-sidebar px-2 py-2.5 text-sidebar-foreground md:flex",
          "transition-[width] duration-[220ms] ease-out",
          collapsed ? "w-16" : "w-56",
        )}
      >
        <div className="mb-2 flex h-10 items-center">
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!collapsed}
            data-tip="Expand sidebar"
            className={cn(
              "inline-flex size-9 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-[margin] duration-200 hover:bg-sidebar-accent hover:text-foreground",
              collapsed ? "ml-[0.375rem]" : "ml-0", // centred in the rail; in line with the nav icons when open
            )}
          >
            <Menu className="size-[1.125rem]" />
          </button>
          <span className={cn(LABEL(collapsed), "ml-1.5 flex items-center gap-2")}>
            <span className="inline-flex size-6 items-center justify-center rounded-md bg-primary text-[0.6875rem] font-bold text-primary-foreground">JT</span>
            <span className="text-sm font-semibold tracking-tight">Job Tracker</span>
          </span>
        </div>
        <button
          type="button"
          onClick={open}
          aria-label={collapsed ? "New application" : undefined}
          data-tip="New application (N)"
          className={cn(ROW, PAD(collapsed), "mb-3 h-9 bg-primary text-[0.8125rem] font-medium text-primary-foreground shadow-sm hover:opacity-90")}
        >
          <Plus className="size-4 shrink-0" />
          <span className={cn(LABEL(collapsed), "flex-1 text-left")}>New application</span>
          {!collapsed && <kbd className="mr-2 rounded bg-primary-foreground/20 px-1.5 text-[0.625rem]">N</kbd>}
        </button>
        <nav className="grid gap-0.5" aria-label="Main">
          <Suspense fallback={null}>
            <SidebarNav reviewCount={reviewCount} collapsed={collapsed} />
          </Suspense>
        </nav>
        <div className="mt-auto border-t pt-2">
          <div data-tip="Account">
            <AccountChip collapsed={collapsed} />
          </div>
        </div>
      </aside>

      <div
        className={cn(
          "flex min-w-0 flex-1 flex-col",
          docked && phase === "open" && "md:pr-[26.5rem]", // docked panel: the content makes room, with a gap
        )}
      >
        <DemoBanner />
        {/* Top bar: sync on the left; notifications, then activity, on the right; on phones also brand + avatar */}
        <header className="sticky top-0 z-30 flex h-14 items-center gap-1 border-b bg-background/85 px-2 backdrop-blur-md md:h-12 md:px-4">
          <span className="flex items-center gap-2 pl-2 md:hidden">
            <span className="inline-flex size-6 items-center justify-center rounded-md bg-primary text-[0.6875rem] font-bold text-primary-foreground">JT</span>
            <span className="text-sm font-semibold tracking-tight">Job Tracker</span>
          </span>
          <div className="ml-auto flex items-center gap-0.5 md:ml-0 md:flex-1">
            <SyncStatus />
          </div>
          <div className="flex items-center gap-0.5">
            <NotificationsBell />
            <ActivityButton phase={phase} onOpen={openActivity} />
            <span className="md:hidden">
              <MobileAccountButton />
            </span>
          </div>
        </header>
        <SyncNotice />
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 pb-28 pt-5 md:px-6 md:pb-10 md:pt-6">{children}</main>
      </div>

      {collapsed && tip && (
        <div
          role="tooltip"
          className="pointer-events-none fixed z-[60] -translate-y-1/2 whitespace-nowrap rounded-md bg-foreground px-2 py-1 text-xs font-medium text-background shadow-md animate-in fade-in-0 slide-in-from-left-1 duration-150"
          style={{ left: tip.x, top: tip.y }}
        >
          {tip.text}
        </div>
      )}

      <ActivityPanel phase={phase} from={from} docked={docked} onClose={closeActivity} onClosed={closed} />

      {/* Phone: bottom tabs with the add button in the middle */}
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
      <SettingsProvider>
        <Shell>{children}</Shell>
      </SettingsProvider>
    </AddApplicationProvider>
  );
}
