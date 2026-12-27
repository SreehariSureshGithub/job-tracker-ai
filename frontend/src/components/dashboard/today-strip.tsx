"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CalendarClock, Check, ChevronDown, ClipboardCheck, MailWarning, RefreshCw, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { NotDelivered } from "@/components/status-chip";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { formatDate, formatDateTime, todayLocal } from "@/lib/format";
import type { ActionPanel, FollowUpDue, Insight } from "@/lib/types";
import { cn } from "@/lib/utils";

const TOP = 5;

/** "Mark followed up" needs a second, explicit click: an accidental tap must not record a follow-up. */
function MarkFollowedUp({ f, onDone }: { f: FollowUpDue; onDone: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(false), 5000);
    return () => clearTimeout(t);
  }, [confirming]);

  async function save() {
    setBusy(true);
    try {
      await api(`/applications/${f.app_code}`, {
        method: "PATCH",
        body: { follow_up_count: f.follow_up_count + 1, last_follow_up_date: todayLocal(), expected_updated_at: f.updated_at },
      });
      toast.success(`${f.company}: follow-up #${f.follow_up_count + 1} recorded`);
      onDone();
      window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
    } catch (e) {
      toast.error(e instanceof ApiError && e.status === 409 ? `${f.app_code} was changed elsewhere; refresh and try again.` : (e as Error).message);
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  if (!confirming)
    return (
      <Button variant="ghost" size="sm" className="h-11 shrink-0 text-xs md:h-7" onClick={() => setConfirming(true)}>
        Mark followed up
      </Button>
    );
  return (
    <span className="flex shrink-0 items-center gap-1">
      <Button size="sm" className="h-11 text-xs md:h-7" disabled={busy} onClick={() => void save()}>
        <Check className="size-3.5" /> Record #{f.follow_up_count + 1}
      </Button>
      <Button variant="ghost" size="sm" className="h-11 text-xs md:h-7" onClick={() => setConfirming(false)}>
        Cancel
      </Button>
    </span>
  );
}

function Tile({
  icon: Icon,
  label,
  count,
  hint,
  tone,
  open,
  onToggle,
  href,
}: {
  icon: React.ElementType;
  label: string;
  count: number;
  hint: string;
  tone: string;
  open?: boolean;
  onToggle?: () => void;
  href?: string;
}) {
  const body = (
    <>
      <span className={cn("inline-flex size-8 shrink-0 items-center justify-center rounded-md", tone)}>
        <Icon className="size-4" />
      </span>
      <span className="grid min-w-0 flex-1 text-left leading-tight">
        <span className="flex items-baseline gap-1.5">
          <span className="text-lg font-semibold tabular-nums">{count}</span>
          <span className="truncate text-[0.8125rem] font-medium">{label}</span>
        </span>
        <span className="text-xs leading-snug text-muted-foreground">{hint}</span>
      </span>
      {onToggle && <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />}
    </>
  );
  const cls = "surface flex min-h-14 w-full items-center gap-3 px-3 py-2.5 transition-colors hover:bg-accent/60";
  if (href) return <Link href={href} className={cls}>{body}</Link>;
  return (
    <button type="button" aria-expanded={open} onClick={onToggle} className={cn(cls, open && "ring-1 ring-primary/30")}>
      {body}
    </button>
  );
}

/** Today: follow-ups due, upcoming interviews, open review items. Small tiles that expand or link. */
export function TodayStrip() {
  const [panel, setPanel] = useState<ActionPanel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<"followups" | "interviews" | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const on = () => setTick((n) => n + 1);
    window.addEventListener(REVIEW_CHANGED, on);
    window.addEventListener(APPLICATIONS_CHANGED, on);
    return () => {
      window.removeEventListener(REVIEW_CHANGED, on);
      window.removeEventListener(APPLICATIONS_CHANGED, on);
    };
  }, []);
  useEffect(() => {
    const ctrl = new AbortController();
    api<ActionPanel>("/stats/actions", { signal: ctrl.signal })
      .then((p) => {
        setPanel(p);
        setError(null);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [tick]);

  if (error) return <p role="alert" className="text-sm text-red-700 dark:text-red-300">Could not load today&apos;s actions: {error}</p>;
  if (!panel)
    return (
      <div className="grid grid-cols-1 gap-2 @xl:grid-cols-3">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-14" />
        ))}
      </div>
    );

  const fu = panel.follow_ups_due;
  const iv = panel.interviews;
  const ivCount = iv.timed.length + iv.untimed.length;
  const next = iv.timed[0];
  const toggle = (k: "followups" | "interviews") => setOpen((o) => (o === k ? null : k));

  return (
    <section aria-label="Today" className="grid grid-cols-1 gap-2">
      <div className="grid grid-cols-1 gap-2 @xl:grid-cols-3">
        <Tile
          icon={MailWarning}
          label={fu.length === 1 ? "follow-up due" : "follow-ups due"}
          count={fu.length}
          hint={fu.length ? `Oldest: ${fu[0].company}, ${fu[0].days_since} days` : "None due"}
          tone="bg-amber-500/10 text-amber-700 dark:text-amber-400"
          open={open === "followups"}
          onToggle={fu.length ? () => toggle("followups") : undefined}
          href={fu.length ? undefined : "/applications"}
        />
        <Tile
          icon={CalendarClock}
          label={ivCount === 1 ? "interview" : "interviews"}
          count={ivCount}
          hint={next ? `Next: ${next.company}, ${formatDateTime(next.interview_at)}` : iv.untimed.length ? `${iv.untimed[0].company}: time not set` : "None scheduled"}
          tone="bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
          open={open === "interviews"}
          onToggle={ivCount ? () => toggle("interviews") : undefined}
          href={ivCount ? undefined : "/applications?status=Interview+Scheduled"}
        />
        <Tile
          icon={ClipboardCheck}
          label="to review"
          count={panel.needs_review}
          hint={panel.needs_review ? "Decisions the sync left for you" : "Nothing waiting"}
          tone="bg-primary/10 text-primary"
          href="/review"
        />
      </div>

      {open === "followups" && (
        <div className="surface animate-in fade-in-0 slide-in-from-top-1 p-1.5 duration-150">
          <ul className="divide-y">
            {fu.slice(0, TOP).map((f) => (
              <li key={f.app_code} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 py-1.5">
                <Link href={`/applications/${f.app_code}`} className="inline-flex min-h-11 min-w-0 flex-1 items-center gap-2 text-sm md:min-h-8">
                  <span className="truncate font-medium">{f.company}</span>
                  <span className="hidden truncate text-muted-foreground sm:inline">{f.role}</span>
                  {f.undelivered && <NotDelivered className="shrink-0" />}
                </Link>
                <span className="text-xs tabular-nums text-muted-foreground">
                  {f.days_since}d since {formatDate(f.last_contact)} · {f.follow_up_count} sent
                </span>
                <MarkFollowedUp f={f} onDone={() => setPanel((p) => (p ? { ...p, follow_ups_due: p.follow_ups_due.filter((x) => x.app_code !== f.app_code) } : p))} />
              </li>
            ))}
          </ul>
          <div className="flex items-center justify-between px-2 pb-1 pt-1.5">
            <span className="meta">Direct Email, nothing back since you last wrote. Two follow-ups at most.</span>
            <Link href="/applications?due=followup" className="inline-flex min-h-11 items-center text-xs font-medium text-primary hover:underline md:min-h-0">
              View all {fu.length} →
            </Link>
          </div>
        </div>
      )}

      {open === "interviews" && (
        <div className="surface animate-in fade-in-0 slide-in-from-top-1 p-1.5 duration-150">
          <ul className="divide-y">
            {iv.timed.map((i) => (
              <li key={i.app_code} className="flex items-center gap-3 px-2 py-1.5 text-sm">
                <Link href={`/applications/${i.app_code}`} className="inline-flex min-h-11 flex-1 items-center gap-2 md:min-h-8">
                  <span className="font-medium">{i.company}</span> <span className="truncate text-muted-foreground">{i.role}</span>
                </Link>
                <span className="text-xs tabular-nums">{formatDateTime(i.interview_at)}</span>
              </li>
            ))}
            {iv.untimed.map((i) => (
              <li key={i.app_code} className="flex items-center gap-3 px-2 py-1.5 text-sm">
                <Link href={`/applications/${i.app_code}`} className="inline-flex min-h-11 flex-1 items-center gap-2 md:min-h-8">
                  <span className="font-medium">{i.company}</span> <span className="truncate text-muted-foreground">{i.role}</span>
                </Link>
                <span className="text-xs text-amber-700 dark:text-amber-400">time not set</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** One quiet line: this week's insight. */
export function InsightLine() {
  const [insight, setInsight] = useState<Insight | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    api<Insight>("/stats/insight")
      .then(setInsight)
      .catch(() => setFailed(true));
  }, []);
  async function refresh() {
    setBusy(true);
    try {
      setInsight(await api<Insight>("/stats/insight/refresh", { method: "POST" }));
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (failed) return null;
  return (
    <div className="flex items-center gap-2.5 rounded-lg border border-primary/15 bg-primary/[0.04] px-3 py-2">
      <Sparkles className="size-4 shrink-0 text-primary" />
      {insight ? (
        <p className="min-w-0 flex-1 text-[0.8125rem] leading-snug">
          {insight.text}{" "}
          <span className="text-xs text-muted-foreground">· {insight.source === "ai" ? "AI, from your totals only" : "from your totals"}</span>
        </p>
      ) : (
        <Skeleton className="h-4 flex-1" />
      )}
      <button
        type="button"
        aria-label="Refresh insight"
        disabled={busy}
        onClick={() => void refresh()}
        className="inline-flex size-11 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground md:size-7"
      >
        <RefreshCw className={cn("size-3.5", busy && "animate-spin")} />
      </button>
    </div>
  );
}
