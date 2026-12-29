"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAddApplication, APPLICATIONS_CHANGED } from "@/components/add-application";
import { InsightLine, TodayStrip } from "@/components/dashboard/today-strip";
import { PlatformChart, RepliesChart, StatusBars, WeeklyChart, type ChartsData } from "@/components/dashboard/charts";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";

type Overview = {
  total: number;
  this_week: number;
  waiting: number;
  replies: number;
  response_rate: number;
  in_progress: number;
  rejected: number;
  ghosted: number;
  offers: number;
  ghosted_after_days: number;
};

type Loaded = { overview: Overview; charts: ChartsData };

function Stat({ label, value, sub, href, accent }: { label: string; value: React.ReactNode; sub?: React.ReactNode; href?: string; accent?: boolean }) {
  const body = (
    <>
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className={`mt-0.5 text-2xl font-semibold tabular-nums tracking-tight ${accent ? "text-primary" : ""}`}>{value}</div>
      {sub && <div className="text-[0.6875rem] leading-snug text-muted-foreground">{sub}</div>}
    </>
  );
  const cls = "surface block min-h-11 px-3.5 py-3";
  return href ? (
    <Link href={href} className={`${cls} transition-colors hover:bg-accent/60`}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function DaysTile({ d }: { d: ChartsData["days_to_first_reply"] }) {
  return (
    <section className="surface flex flex-wrap items-baseline gap-x-6 gap-y-1 p-4">
      <h2 className="section-title">Average days to first reply</h2>
      {d.average === null ? (
        <p className="text-sm text-muted-foreground">No replies yet, so there is nothing to average.</p>
      ) : (
        <>
          <div className="text-3xl font-semibold tabular-nums tracking-tight">
            {d.average} <span className="text-sm font-normal text-muted-foreground">days</span>
          </div>
          <p className="meta basis-full">
            Median {d.median} days across {d.sample} replied applications.
            {d.source === "status_estimate" && " Estimated from each application’s last update until Gmail sync supplies real reply dates."}
          </p>
        </>
      )}
    </section>
  );
}

export function DashboardView() {
  const { open: openAdd } = useAddApplication();
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const on = () => setTick((n) => n + 1);
    window.addEventListener(APPLICATIONS_CHANGED, on);
    return () => window.removeEventListener(APPLICATIONS_CHANGED, on);
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    Promise.all([
      api<Overview>("/stats/overview", { signal: ctrl.signal }),
      api<ChartsData>("/stats/charts", { signal: ctrl.signal }),
    ])
      .then(([overview, charts]) => {
        setData({ overview, charts });
        setError(null);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [tick]);

  if (error && !data)
    return (
      <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
        <span>Could not load the dashboard: {error}</span>
        <Button variant="outline" onClick={() => setTick((n) => n + 1)}>
          Retry
        </Button>
      </div>
    );

  if (data && data.overview.total === 0)
    return (
      <div className="surface grid justify-items-center gap-1 p-10 text-center">
        <p className="section-title">No applications yet</p>
        <p className="max-w-sm text-sm text-muted-foreground">Add one by hand, or run a Gmail sync and confirmations will create them for you.</p>
        <Button className="mt-3" onClick={openAdd}>
          Add application
        </Button>
      </div>
    );

  const o = data?.overview;
  const c = data?.charts;
  // Today and the insight load their own data: they are rendered from the start (in the same place in the tree), so
  // their requests go out together with the stats and charts instead of waiting for them.
  return (
    <div className="grid grid-cols-1 gap-5">
      <div className="grid grid-cols-2 gap-2 @2xl:grid-cols-3 @5xl:grid-cols-6">
        {o ? (
          <>
            <Stat label="Total" value={o.total} sub={`+${o.this_week} this week`} href="/applications" accent />
            <Stat label="Waiting" value={o.waiting} sub="no reply yet" href="/applications?status=Waiting+for+Reply" />
            <Stat label="Replies" value={o.replies} sub={`${(o.response_rate * 100).toFixed(1)}% response rate`} />
            <Stat
              label="In progress"
              value={o.in_progress}
              sub="review, next stage, interview"
              href="/applications?status=Under+Review&status=Moved+to+Next+Stage&status=Interview+Scheduled"
            />
            <Stat label="Rejected" value={o.rejected} href="/applications?status=Rejected" />
            <Stat label="Ghosted" value={o.ghosted} sub={`silent ${o.ghosted_after_days}+ days`} href="/applications?status=Ghosted" />
          </>
        ) : (
          Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-[4.625rem]" />)
        )}
      </div>

      <div className="grid gap-2">
        <h2 className="section-title">Today</h2>
        <TodayStrip />
      </div>

      <InsightLine />

      <div className="grid grid-cols-1 gap-4 @2xl:grid-cols-2">
        {c ? (
          <>
            <WeeklyChart data={c.per_week} />
            <RepliesChart data={c.status_breakdown} />
            <PlatformChart data={c.by_platform} />
            <StatusBars data={c.status_breakdown} />
          </>
        ) : (
          Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-72" />)
        )}
      </div>

      {c && <DaysTile d={c.days_to_first_reply} />}
    </div>
  );
}
