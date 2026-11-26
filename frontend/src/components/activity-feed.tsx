"use client";

import Link from "next/link";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronRight, History, X } from "lucide-react";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { dayHeading, dayKey, timeOfDay } from "@/lib/format";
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
function Row({ href, onNavigate, nested, children }: { href: string | null; onNavigate?: () => void; nested?: boolean; children: React.ReactNode }) {
  const cls = cn("grid min-h-11 grid-cols-1 gap-1 rounded-md py-2 pr-2", nested ? "pl-3" : "pl-6");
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
    <Row href={it.app_code ? `/applications/${it.app_code}` : null} onNavigate={onNavigate} nested={nested}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[0.6875rem] text-muted-foreground">
        {!nested && <span className={cn("rounded px-1.5 py-px font-medium", ACTOR[it.actor].cls)}>{ACTOR[it.actor].label}</span>}
        <span className="tabular-nums">{timeOfDay(it.at)}</span>
        {it.app_code && <span className="min-w-0 truncate font-medium text-foreground">{it.company ?? it.app_code}</span>}
      </div>
      <div className="text-[0.8125rem] leading-snug [overflow-wrap:anywhere]">{it.title}</div>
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
        className="grid min-h-11 w-full grid-cols-1 gap-1 rounded-md py-2 pl-6 pr-2 text-left transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
      >
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[0.6875rem] text-muted-foreground">
          <span className={cn("rounded px-1.5 py-px font-medium", ACTOR[first.actor].cls)}>{ACTOR[first.actor].label}</span>
          <span className="tabular-nums">{span}</span>
          <span className="rounded bg-muted px-1.5 py-px font-medium tabular-nums">{run.length}</span>
        </span>
        <span className="flex items-start gap-1 text-[0.8125rem] leading-snug">
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{title}</span>
          <ChevronRight className={cn("mt-0.5 size-3.5 shrink-0 text-muted-foreground transition-transform duration-150", open && "rotate-90")} />
        </span>
      </button>
      {open && (
        <div className="ml-6 grid grid-cols-1 divide-y divide-border/50 border-l border-dashed pl-1 animate-in fade-in-0 duration-150">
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
    <div className="grid min-w-0 grid-cols-1">
      {groups.map(([k, list]) => (
        <section key={k} aria-label={dayHeading(k)}>
          <h3 className="sticky top-0 z-10 -mx-2 border-b bg-card/95 px-4 py-1.5 text-[0.6875rem] font-semibold uppercase tracking-wide text-muted-foreground backdrop-blur-sm">
            {dayHeading(k)}
          </h3>
          <ol className="divide-y divide-border/70">
            {collapseRuns(list).map((run) => (
              <li key={run[0].id} className="relative py-1">
                <span className={cn("absolute left-2 top-[1.15rem] size-2 rounded-full", DOT[run[0].kind])} />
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
        <Button variant="ghost" className="mt-1 h-11 w-full md:h-8" disabled={loadingMore} onClick={() => void more()}>
          {loadingMore ? "Loading…" : "Load more"}
        </Button>
      )}
    </div>
  );
}

// ---- the panel -------------------------------------------------------------------------------------------------------

export type PanelPhase = "closed" | "open" | "closing";

const DURATION = 220;
const EASE = "cubic-bezier(0.2, 0, 0, 1)";

function reducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** The header's activity button. While the panel is open its icon lives in the panel title, so the button hides. */
export function ActivityButton({ phase, onOpen }: { phase: PanelPhase; onOpen: (iconRect: DOMRect) => void }) {
  const iconRef = useRef<SVGSVGElement>(null);
  return (
    <button
      type="button"
      id="activity-button"
      aria-label="Activity"
      aria-expanded={phase === "open"}
      aria-controls="activity-panel"
      title="Activity (G V)"
      onClick={() => iconRef.current && onOpen(iconRef.current.getBoundingClientRect())}
      className={cn(
        "hidden size-9 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground md:inline-flex",
        phase !== "closed" && "invisible",
      )}
    >
      <History ref={iconRef} data-activity-button-icon className="size-[1.125rem]" />
    </button>
  );
}

/**
 * A floating panel that slides in from the right. Its title icon flies in from the header button (and back on close),
 * so the button and the title are never shown at the same time. Docked (content makes room) at 1440px+, over the
 * page with a light backdrop below that.
 */
export function ActivityPanel({
  phase,
  from,
  docked,
  onClose,
  onClosed,
}: {
  phase: PanelPhase;
  from: DOMRect | null;
  docked: boolean;
  onClose: () => void;
  onClosed: () => void;
}) {
  const panelRef = useRef<HTMLElement>(null);
  const iconRef = useRef<SVGSVGElement>(null);
  const labelRef = useRef<HTMLSpanElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    const panel = panelRef.current, icon = iconRef.current, label = labelRef.current;
    if (!panel || !icon || !label || phase === "closed") return;
    const slide = panel.offsetWidth + 24;
    if (phase === "open") {
      closeRef.current?.focus({ preventScroll: true });
      if (reducedMotion()) return;
      const to = icon.getBoundingClientRect(); // measured before any transform is applied
      panel.animate([{ transform: `translateX(${slide}px)` }, { transform: "none" }], { duration: DURATION, easing: EASE });
      if (from) {
        // the panel moves by `slide` too: subtract it so the icon travels in a straight line from the button
        const dx = from.left - to.left - slide, dy = from.top - to.top;
        icon.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: DURATION, easing: EASE });
      }
      label.animate([{ opacity: 0, transform: "translateX(-6px)" }, { opacity: 1, transform: "none" }],
        { duration: 160, delay: 70, easing: EASE, fill: "backwards" });
      return;
    }
    // closing: back into the button (whose position is already final: the page has reflowed)
    const target = document.querySelector("[data-activity-button-icon]")?.getBoundingClientRect();
    if (reducedMotion() || !target) {
      onClosed();
      return;
    }
    const cur = icon.getBoundingClientRect();
    const dx = target.left - cur.left - slide, dy = target.top - cur.top;
    label.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 90, easing: EASE, fill: "forwards" });
    panel.animate([{ transform: "none" }, { transform: `translateX(${slide}px)` }], { duration: DURATION, easing: EASE, fill: "forwards" });
    const fly = icon.animate([{ transform: "none" }, { transform: `translate(${dx}px, ${dy}px)` }],
      { duration: DURATION, easing: EASE, fill: "forwards" });
    let done = false;
    fly.finished.then(() => !done && onClosed()).catch(() => {});
    return () => {
      done = true;
    };
  }, [phase, from, onClosed]);

  useEffect(() => {
    if (phase !== "open") return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector('[role="dialog"]') && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [phase, onClose]);

  // Give focus back to the header button after the panel closes (not on first load, when it never opened).
  const wasOpen = useRef(false);
  useEffect(() => {
    if (phase !== "closed") wasOpen.current = true;
    else if (wasOpen.current) {
      wasOpen.current = false;
      document.getElementById("activity-button")?.focus({ preventScroll: true });
    }
  }, [phase]);

  if (phase === "closed") return null;
  return (
    <>
      {!docked && phase === "open" && (
        <div aria-hidden className="fixed inset-0 z-40 hidden bg-black/20 animate-in fade-in-0 duration-200 md:block" onClick={onClose} />
      )}
      <aside
        ref={panelRef}
        id="activity-panel"
        aria-label="Activity"
        className="fixed inset-y-2 right-2 z-50 hidden w-[min(26rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-xl border bg-card shadow-xl md:flex"
      >
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b pl-4 pr-1.5">
          <span className="section-title flex items-center gap-2">
            <History ref={iconRef} className="size-[1.125rem] text-primary" />
            <span ref={labelRef} className="text-sm">Activity</span>
          </span>
          <button
            ref={closeRef}
            type="button"
            aria-label="Close activity"
            onClick={onClose}
            className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
          <ActivityList compact onNavigate={docked ? undefined : onClose} />
        </div>
      </aside>
    </>
  );
}
