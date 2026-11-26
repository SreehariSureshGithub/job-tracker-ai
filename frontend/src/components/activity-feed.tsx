"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { Activity, ChevronRight, PanelRightClose } from "lucide-react";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { dayHeading, dayKey, timeOfDay } from "@/lib/format";
import { useMedia } from "@/lib/use-media";
import type { ActivityItem } from "@/lib/types";
import { cn } from "@/lib/utils";

const ACTOR: Record<ActivityItem["actor"], { label: string; cls: string }> = {
  user: { label: "✋ You", cls: "bg-primary/10 text-primary" },
  claude: { label: "🤖 Claude", cls: "bg-violet-500/10 text-violet-700 dark:text-violet-300" },
  app: { label: "⚙️ App", cls: "bg-muted text-muted-foreground" },
  email: { label: "✉️ E-mail", cls: "bg-sky-500/10 text-sky-700 dark:text-sky-300" },
};

const DOT: Record<ActivityItem["kind"], string> = {
  created: "bg-primary",
  status: "bg-emerald-500",
  followup: "bg-amber-500",
  edit: "bg-muted-foreground/40",
  email_in: "bg-sky-500",
  email_out: "bg-primary/60",
  review: "bg-violet-500",
};

/** One event: the whole row opens its application (a 44px+ target on phones), or is plain text if it has none. */
function Row({ href, onNavigate, children }: { href: string | null; onNavigate?: () => void; children: React.ReactNode }) {
  const cls = "grid min-h-11 gap-0.5 rounded-md px-2 py-1.5";
  if (!href) return <div className={cls}>{children}</div>;
  return (
    <Link href={href} onClick={onNavigate} className={cn(cls, "transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none")}>
      {children}
    </Link>
  );
}

/** Consecutive events by the same actor with the same kind of change (same `group`) become one run. */
export function collapseRuns(list: ActivityItem[]): ActivityItem[][] {
  const runs: ActivityItem[][] = [];
  for (const it of list) {
    const last = runs[runs.length - 1];
    if (last && it.group && last[0].group === it.group && last[0].actor === it.actor) last.push(it);
    else runs.push([it]);
  }
  return runs;
}

function Event({ it, compact, onNavigate, nested = false }: { it: ActivityItem; compact: boolean; onNavigate?: () => void; nested?: boolean }) {
  return (
    <Row href={it.app_code ? `/applications/${it.app_code}` : null} onNavigate={onNavigate}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
        {!nested && <span className={cn("rounded px-1.5 py-px font-medium", ACTOR[it.actor].cls)}>{ACTOR[it.actor].label}</span>}
        <span className="tabular-nums">{timeOfDay(it.at)}</span>
        {it.app_code && <span className="min-w-0 truncate font-medium text-foreground">{it.company ?? it.app_code}</span>}
      </div>
      <div className="text-[13px] leading-snug [overflow-wrap:anywhere]">{it.title}</div>
      {it.detail && <div className={cn("text-xs text-muted-foreground [overflow-wrap:anywhere]", compact ? "line-clamp-1" : "line-clamp-2")}>{it.detail}</div>}
    </Row>
  );
}

/** A collapsed run: "Claude corrected follow-up counts on 12 applications", expandable to the individual events. */
function Run({ run, compact, onNavigate }: { run: ActivityItem[]; compact: boolean; onNavigate?: () => void }) {
  const [open, setOpen] = useState(false);
  const first = run[0];
  const title = (first.group_title ?? first.title).replace("{n}", String(run.length));
  const span = timeOfDay(run[run.length - 1].at) === timeOfDay(first.at) ? timeOfDay(first.at) : `${timeOfDay(run[run.length - 1].at)}–${timeOfDay(first.at)}`;
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="grid min-h-11 w-full gap-0.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
      >
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
          <span className={cn("rounded px-1.5 py-px font-medium", ACTOR[first.actor].cls)}>{ACTOR[first.actor].label}</span>
          <span className="tabular-nums">{span}</span>
          <span className="rounded bg-muted px-1.5 py-px font-medium tabular-nums">{run.length}</span>
        </span>
        <span className="flex items-start gap-1 text-[13px] leading-snug">
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{title}</span>
          <ChevronRight className={cn("mt-0.5 size-3.5 shrink-0 text-muted-foreground transition-transform duration-150", open && "rotate-90")} />
        </span>
      </button>
      {open && (
        <div className="ml-2 grid gap-0.5 border-l border-dashed pl-2 animate-in fade-in-0 duration-150">
          {run.map((it) => (
            <Event key={it.id} it={it} compact={compact} onNavigate={onNavigate} nested />
          ))}
        </div>
      )}
    </div>
  );
}

/** The feed itself: newest first, grouped by Dubai day, runs of the same change collapsed. */
export function ActivityList({ compact = false, onNavigate }: { compact?: boolean; onNavigate?: () => void }) {
  const [items, setItems] = useState<ActivityItem[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    api<{ items: ActivityItem[]; next_before: string | null }>("/activity", { query: { limit: 60 } })
      .then((r) => {
        setItems(r.items);
        setNext(r.next_before);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    api<{ items: ActivityItem[]; next_before: string | null }>("/activity", { query: { limit: 60 } })
      .then((r) => {
        setItems(r.items);
        setNext(r.next_before);
      })
      .catch((e: Error) => setError(e.message));
    window.addEventListener(APPLICATIONS_CHANGED, reload);
    window.addEventListener(REVIEW_CHANGED, reload);
    return () => {
      window.removeEventListener(APPLICATIONS_CHANGED, reload);
      window.removeEventListener(REVIEW_CHANGED, reload);
    };
  }, [reload]);

  async function more() {
    if (!next) return;
    setLoadingMore(true);
    try {
      const r = await api<{ items: ActivityItem[]; next_before: string | null }>("/activity", { query: { limit: 60, before: next } });
      setItems((cur) => [...(cur ?? []), ...r.items.filter((i) => !(cur ?? []).some((c) => c.id === i.id))]);
      setNext(r.next_before);
    } finally {
      setLoadingMore(false);
    }
  }

  if (error) return <p className="p-3 text-sm text-red-700 dark:text-red-300">Could not load activity: {error}</p>;
  if (!items)
    return (
      <div className="grid gap-2 p-3">
        {Array.from({ length: 6 }).map((_, i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  if (!items.length) return <p className="p-4 text-sm text-muted-foreground">Nothing has happened yet.</p>;

  const groups: [string, ActivityItem[]][] = [];
  for (const it of items) {
    const k = dayKey(it.at);
    if (!groups.length || groups[groups.length - 1][0] !== k) groups.push([k, []]);
    groups[groups.length - 1][1].push(it);
  }

  return (
    <div className="grid gap-4">
      {groups.map(([k, list]) => (
        <section key={k} aria-label={dayHeading(k)}>
          <h3 className="sticky top-0 z-10 bg-inherit px-1 py-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{dayHeading(k)}</h3>
          <ol className="relative grid gap-0.5 border-l border-border pl-3 ml-2">
            {collapseRuns(list).map((run) => (
              <li key={run[0].id} className="relative">
                <span className={cn("absolute -left-[17px] top-3 size-2 rounded-full ring-2 ring-background", DOT[run[0].kind])} />
                {run.length > 1 ? (
                  <Run run={run} compact={compact} onNavigate={onNavigate} />
                ) : (
                  <Event it={run[0]} compact={compact} onNavigate={onNavigate} />
                )}
              </li>
            ))}
          </ol>
        </section>
      ))}
      {next && (
        <Button variant="ghost" className="h-11 w-full md:h-8" disabled={loadingMore} onClick={() => void more()}>
          {loadingMore ? "Loading…" : "Load more"}
        </Button>
      )}
    </div>
  );
}

const RAIL_KEY = "jt.activityRail";

/** ≥1440px: docked right rail, collapsible (remembered per browser). */
export function ActivityRail({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <aside
      aria-label="Activity"
      className={cn(
        "sticky top-0 hidden h-dvh shrink-0 flex-col border-l bg-sidebar transition-[width] duration-200 min-[1440px]:flex",
        open ? "w-80" : "w-0 border-l-0",
      )}
    >
      {open && (
        <>
          <div className="flex h-12 items-center justify-between border-b px-3">
            <span className="section-title flex items-center gap-2">
              <Activity className="size-4 text-muted-foreground" /> Activity
            </span>
            <Button variant="ghost" size="icon" className="size-8" aria-label="Hide activity" onClick={onToggle}>
              <PanelRightClose />
            </Button>
          </div>
          <div className="flex-1 overflow-y-auto bg-sidebar p-2">
            <ActivityList compact />
          </div>
        </>
      )}
    </aside>
  );
}

const railListeners = new Set<() => void>();

function readRail(): boolean {
  try {
    return window.localStorage.getItem(RAIL_KEY) !== "closed";
  } catch {
    return true;
  }
}

export function useRailState(): [boolean, () => void] {
  const open = useSyncExternalStore(
    (cb) => {
      railListeners.add(cb);
      return () => railListeners.delete(cb);
    },
    readRail,
    () => true,
  );
  const toggle = useCallback(() => {
    try {
      window.localStorage.setItem(RAIL_KEY, readRail() ? "closed" : "open");
    } catch {
      /* private mode: fine, just not remembered */
    }
    railListeners.forEach((l) => l());
  }, []);
  return [open, toggle];
}

/** The one header button: at 1440px+ it shows/hides the docked rail; on smaller laptops it opens a slide-over. */
export function ActivityButton({ railOpen, onToggleRail }: { railOpen: boolean; onToggleRail: () => void }) {
  const [open, setOpen] = useState(false);
  const docked = useMedia("(min-width: 1440px)", true);
  const pressed = docked ? railOpen : open;
  return (
    <>
      <button
        type="button"
        aria-label={docked ? (railOpen ? "Hide activity" : "Show activity") : "Activity"}
        aria-pressed={pressed}
        title="Activity (G V)"
        onClick={() => (docked ? onToggleRail() : setOpen(true))}
        className={cn(
          "hidden size-9 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground md:inline-flex",
          pressed && "bg-accent text-foreground",
        )}
      >
        <Activity className="size-[18px]" />
      </button>
      <Sheet open={open && !docked} onOpenChange={setOpen}>
        <SheetContent side="right" className="w-[22rem] gap-0 p-0 sm:max-w-[22rem]">
          <div className="flex h-12 items-center border-b px-4">
            <SheetTitle className="section-title">Activity</SheetTitle>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            <ActivityList compact onNavigate={() => setOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
