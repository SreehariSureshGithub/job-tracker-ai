"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAddApplication, APPLICATIONS_CHANGED } from "@/components/add-application";
import { AwayPanel } from "@/components/away-panel";
import { ActionPanel, InsightCard } from "@/components/dashboard/action-panel";
import { FunnelChart, PlatformChart, StatusBars, WeeklyChart, type ChartsData } from "@/components/dashboard/charts";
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

function Stat({ label, value, sub, href }: { label: string; value: React.ReactNode; sub?: React.ReactNode; href?: string }) {
  const body = (
    <>
      <div className="text-sm text-muted-foreground">{label}</div>
      <div className="mt-1 text-3xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="mt-1 text-xs text-muted-foreground">{sub}</div>}
    </>
  );
  const cls = "block min-h-11 rounded-xl border bg-card p-4";
  return href ? (
    <Link href={href} className={`${cls} hover:bg-muted/50`}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function DaysTile({ d }: { d: ChartsData["days_to_first_reply"] }) {
  return (
    <section className="rounded-xl border bg-card p-4">
      <h2 className="font-semibold">Average days to first reply</h2>
      {d.average === null ? (
        <p className="mt-2 text-sm text-muted-foreground">No replies yet.</p>
      ) : (
        <>
          <div className="mt-2 text-5xl font-semibold tabular-nums">
            {d.average} <span className="text-lg font-normal text-muted-foreground">days</span>
          </div>
          <p className="mt-2 text-sm text-muted-foreground">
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

  if (!data)
    return (
      <div className="grid gap-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-72" />
          ))}
        </div>
      </div>
    );

  const { overview: o, charts: c } = data;

  if (o.total === 0)
    return (
      <div className="rounded-lg border border-dashed p-10 text-center">
        <p className="font-medium">No applications yet</p>
        <p className="mt-1 text-sm text-muted-foreground">Add your first application and the dashboard will fill in.</p>
        <Button className="mt-4" onClick={openAdd}>
          Add application
        </Button>
      </div>
    );

  return (
    <div className="grid gap-4">
      <AwayPanel />
      <InsightCard />
      <ActionPanel />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
        <Stat label="Total applications" value={o.total} sub={`+${o.this_week} this week`} href="/applications" />
        <Stat label="Waiting" value={o.waiting} sub="no reply yet" href="/applications?status=Waiting+for+Reply" />
        <Stat label="Replies" value={o.replies} sub={`${(o.response_rate * 100).toFixed(1)}% response rate`} />
        <Stat
          label="In progress"
          value={o.in_progress}
          sub="review · next stage · interview"
          href="/applications?status=Under+Review&status=Moved+to+Next+Stage&status=Interview+Scheduled"
        />
        <Stat label="Rejected" value={o.rejected} href="/applications?status=Rejected" />
        <Stat label="Ghosted" value={o.ghosted} sub={`no reply after ${o.ghosted_after_days} days`} href="/applications?status=Ghosted" />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <WeeklyChart data={c.per_week} />
        <FunnelChart data={c.funnel} />
        <PlatformChart data={c.by_platform} />
        <StatusBars data={c.status_breakdown} />
      </div>

      <DaysTile d={c.days_to_first_reply} />
    </div>
  );
}
