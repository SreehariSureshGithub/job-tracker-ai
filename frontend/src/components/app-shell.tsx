"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useTheme } from "next-themes";
import { BriefcaseBusiness, ClipboardCheck, LayoutDashboard, LogOut, Moon, Plus, Settings, Sun } from "lucide-react";

import { Button } from "@/components/ui/button";
import { AddApplicationProvider, useAddApplication } from "@/components/add-application";
import { useSignOut } from "@/components/auth-gate";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/applications", label: "Applications", icon: BriefcaseBusiness },
  { href: "/review", label: "Needs review", icon: ClipboardCheck },
  { href: "/settings", label: "Settings", icon: Settings },
];

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function ThemeToggle({ className }: { className?: string }) {
  const { resolvedTheme, setTheme } = useTheme();
  return (
    <Button
      variant="ghost"
      size="icon"
      className={className}
      aria-label="Toggle dark mode"
      onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
    >
      <Sun className="hidden dark:block" />
      <Moon className="dark:hidden" />
    </Button>
  );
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
    <span className={cn("rounded-full bg-amber-500 px-1.5 text-[11px] font-semibold leading-5 text-white", className)} aria-label={`${n} open`}>
      {n > 99 ? "99+" : n}
    </span>
  );
}

function NavLinks({ variant, reviewCount }: { variant: "sidebar" | "bottom"; reviewCount: number }) {
  const pathname = usePathname();
  return (
    <>
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return variant === "sidebar" ? (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-sidebar-accent",
              active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
            )}
          >
            <Icon className="size-4" /> {label}
            {href === "/review" && <CountBadge n={reviewCount} className="ml-auto" />}
          </Link>
        ) : (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex min-h-16 flex-col items-center justify-center gap-1 px-1 text-[11px] text-muted-foreground",
              active && "font-medium text-foreground",
            )}
          >
            <span className="relative">
              <Icon className="size-5" />
              {href === "/review" && <CountBadge n={reviewCount} className="absolute -top-2 left-3" />}
            </span>
            <span className="max-w-full truncate">{label}</span>
          </Link>
        );
      })}
    </>
  );
}

/** Global keyboard shortcuts: `/` focuses search, `n` opens Add application. */
function useGlobalShortcuts() {
  const router = useRouter();
  const { open } = useAddApplication();
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (document.querySelector('[role="dialog"]')) return;
      if (e.key === "/") {
        e.preventDefault();
        const el = document.querySelector<HTMLInputElement>("[data-search-input]");
        if (el) el.focus();
        else router.push("/applications?focus=search");
      } else if (e.key === "n") {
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
  const signOut = useSignOut();
  const reviewCount = useReviewCount();
  useGlobalShortcuts();

  return (
    <div className="min-h-dvh md:pl-60">
      {/* Laptop: fixed sidebar */}
      <aside className="fixed inset-y-0 left-0 hidden w-60 flex-col border-r bg-sidebar p-3 text-sidebar-foreground md:flex">
        <div className="px-2 py-3 text-lg font-semibold">Job Tracker AI</div>
        <Button className="mb-3 justify-start" onClick={open}>
          <Plus /> Add application
          <kbd className="ml-auto rounded bg-primary-foreground/20 px-1.5 text-[10px]">n</kbd>
        </Button>
        <nav className="flex flex-1 flex-col gap-1" aria-label="Main">
          <Suspense fallback={null}>
            <NavLinks variant="sidebar" reviewCount={reviewCount} />
          </Suspense>
        </nav>
        <div className="flex items-center gap-1">
          <ThemeToggle />
          <Button variant="ghost" size="icon" aria-label="Sign out" onClick={signOut}>
            <LogOut />
          </Button>
        </div>
      </aside>

      {/* Mobile: top bar */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b bg-background/95 px-4 backdrop-blur md:hidden">
        <span className="font-semibold">Job Tracker AI</span>
        <div className="flex items-center gap-1">
          <ThemeToggle />
          <Button size="icon" aria-label="Add application" onClick={open}>
            <Plus />
          </Button>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl px-4 py-4 pb-24 md:px-8 md:py-8 md:pb-8">{children}</main>

      {/* Mobile: bottom nav */}
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 border-t bg-background pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        <Suspense fallback={null}>
          <NavLinks variant="bottom" reviewCount={reviewCount} />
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
