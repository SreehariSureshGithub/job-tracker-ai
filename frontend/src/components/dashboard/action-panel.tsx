"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CalendarClock, ClipboardCheck, MailWarning, RefreshCw, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { formatDate, formatDateTime, todayLocal } from "@/lib/format";
import type { ActionPanel as Panel, FollowUpDue, Insight } from "@/lib/types";
import { cn } from "@/lib/utils";

const SHOW = 5;

function Box({ icon: Icon, title, children }: { icon: React.ElementType; title: string; children: React.ReactNode }) {
  return (
    <section className="grid content-start gap-3 rounded-xl border bg-card p-4">
      <h2 className="flex items-center gap-2 font-semibold">
        <Icon className="size-4 text-muted-foreground" /> {title}
      </h2>
      {children}
    </section>
  );
}

function FollowUps({ items, afterDays, onDone }: { items: FollowUpDue[]; afterDays: number; onDone: (code: string) => void }) {
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  async function mark(f: FollowUpDue) {
    setBusy(f.app_code);
    try {
      await api(`/applications/${f.app_code}`, {
        method: "PATCH",
        body: { follow_up_count: f.follow_up_count + 1, last_follow_up_date: todayLocal(), expected_updated_at: f.updated_at },
      });
      toast.success(`${f.app_code}: follow-up #${f.follow_up_count + 1} recorded`);
      onDone(f.app_code);
      window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
    } catch (e) {
      toast.error(e instanceof ApiError && e.status === 409 ? `${f.app_code} was changed elsewhere; refresh and try again.` : (e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (!items.length) return <p className="text-sm text-muted-foreground">Nothing due. Direct Email applications get flagged after {afterDays} days without a reply.</p>;
  return (
    <>
      <p className="text-sm text-muted-foreground">
        Direct Email applications with no reply for {afterDays}+ days since you last wrote.
      </p>
      <ul className="grid gap-2">
        {(all ? items : items.slice(0, SHOW)).map((f) => (
          <li key={f.app_code} className="grid gap-1 rounded-lg border p-2.5 text-sm">
            <Link href={`/applications/${f.app_code}`} className="inline-flex min-h-11 items-center font-medium hover:underline md:min-h-0">
              <span>
                {f.company} <span className="font-normal text-muted-foreground">· {f.role}</span>
              </span>
            </Link>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>
                {f.days_since} days since {formatDate(f.last_contact)} · {f.follow_up_count} follow-up{f.follow_up_count === 1 ? "" : "s"} so far
              </span>
              <Button variant="outline" className="h-11 md:h-7" disabled={busy === f.app_code} onClick={() => void mark(f)}>
                Mark followed up
              </Button>
            </div>
          </li>
        ))}
      </ul>
      {items.length > SHOW && (
        <Button variant="ghost" className="h-11 w-fit md:h-8" onClick={() => setAll((v) => !v)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </Button>
      )}
    </>
  );
}

export function ActionPanel() {
  const [panel, setPanel] = useState<Panel | null>(null);
  const [error, setError] = useState<string | null>(null);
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
    api<Panel>("/stats/actions", { signal: ctrl.signal })
      .then((p) => {
        setPanel(p);
        setError(null);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [tick]);

  if (error) return <p role="alert" className="text-sm text-red-700 dark:text-red-300">Could not load actions: {error}</p>;
  if (!panel)
    return (
      <div className="grid gap-4 lg:grid-cols-3">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-40" />
        ))}
      </div>
    );
  const iv = panel.interviews;
  return (
    <div className="grid items-start gap-4 lg:grid-cols-3">
      <Box icon={MailWarning} title={`Follow-ups due (${panel.follow_ups_due.length})`}>
        <FollowUps
          items={panel.follow_ups_due}
          afterDays={panel.follow_up_after_days}
          onDone={(code) => setPanel((p) => (p ? { ...p, follow_ups_due: p.follow_ups_due.filter((f) => f.app_code !== code) } : p))}
        />
      </Box>
      <Box icon={CalendarClock} title="Upcoming interviews">
        {iv.timed.length === 0 && iv.untimed.length === 0 && <p className="text-sm text-muted-foreground">None scheduled.</p>}
        <ul className="grid gap-2 text-sm">
          {iv.timed.map((i) => (
            <li key={i.app_code}>
              <Link href={`/applications/${i.app_code}`} className="inline-flex min-h-11 items-center font-medium hover:underline md:min-h-0">
                {i.company}
              </Link>{" "}
              <span className="text-muted-foreground">· {i.role}</span>
              <div className="text-xs">{formatDateTime(i.interview_at)} (Dubai)</div>
            </li>
          ))}
          {iv.untimed.map((i) => (
            <li key={i.app_code}>
              <Link href={`/applications/${i.app_code}`} className="inline-flex min-h-11 items-center font-medium hover:underline md:min-h-0">
                {i.company}
              </Link>{" "}
              <span className="text-muted-foreground">· {i.role}</span>
              <div className="text-xs text-amber-700 dark:text-amber-300">Interview scheduled, time not set</div>
            </li>
          ))}
        </ul>
      </Box>
      <Box icon={ClipboardCheck} title="Needs review">
        <p className="text-3xl font-semibold tabular-nums">{panel.needs_review}</p>
        <p className="text-sm text-muted-foreground">
          {panel.needs_review ? "E-mails and changes the sync left for you to decide." : "Nothing waiting for you."}
        </p>
        {panel.needs_review > 0 && (
          <Link href="/review" className={cn(buttonVariants({ variant: "outline" }), "h-11 w-fit md:h-8")}>
            Review now
          </Link>
        )}
      </Box>
    </div>
  );
}

export function InsightCard() {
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
      setInsight(await api<Insight>("/stats/insight", { query: { refresh: true } }));
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (failed) return null;
  return (
    <section className="flex items-start gap-3 rounded-xl border bg-card p-4" aria-label="This week's insight">
      <Sparkles className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
      <div className="grid flex-1 gap-1">
        <h2 className="text-sm font-semibold">This week</h2>
        {insight ? <p className="text-sm">{insight.text}</p> : <Skeleton className="h-5 w-full" />}
        {insight && (
          <p className="text-xs text-muted-foreground">
            {insight.source === "ai" ? "✨ Written by AI from your totals only" : "From your totals"} · week of {formatDate(insight.week)}
          </p>
        )}
      </div>
      <Button variant="ghost" size="icon" className="size-11 md:size-8" aria-label="Refresh insight" disabled={busy} onClick={() => void refresh()}>
        <RefreshCw className={cn(busy && "animate-spin")} />
      </Button>
    </section>
  );
}
