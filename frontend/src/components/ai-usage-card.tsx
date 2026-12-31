"use client";

import { useCallback, useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Sparkles, TriangleAlert } from "lucide-react";

import { useUser } from "@/components/auth-gate";
import { ChartCard, ChartTooltip } from "@/components/dashboard/chart-card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { clockTime, zoneLabel } from "@/lib/format";
import type { AiUsage } from "@/lib/types";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const short = (iso: string) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const AXIS = { fontSize: 12, fill: "var(--viz-muted)" };

function resetsIn(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}

/** What a member is told in place of the quota: there is no AI for them yet. */
export function memberAiText(waiting: number): string {
  if (!waiting) return "Reading e-mails with AI is not available for your account yet.";
  const [mails, them] = waiting === 1 ? ["e-mail is", "it"] : ["e-mails are", "them"];
  return `${waiting} ${mails} waiting. Reading ${them} with AI is not available for your account yet.`;
}

function Meter({ u }: { u: AiUsage }) {
  const { used, limit } = u.today;
  const ratio = limit > 0 ? Math.min(1, used / limit) : 0;
  const full = limit > 0 && used >= limit;
  const bar = full ? "bg-red-600" : ratio >= 0.8 ? "bg-amber-500" : "bg-primary";
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="text-2xl font-semibold tabular-nums">
          {used}
          <span className="text-base font-normal text-muted-foreground"> / {limit} today</span>
        </p>
        <p className="text-sm text-muted-foreground">
          resets in {resetsIn(u.today.resets_in_seconds)} ({clockTime(u.today.resets_at)} {zoneLabel()})
        </p>
      </div>
      <div
        role="progressbar"
        aria-label="AI calls used today"
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.min(used, limit)}
        className="h-2.5 overflow-hidden rounded-full bg-muted"
      >
        <div className={`h-full rounded-full ${bar}`} style={{ width: `${ratio * 100}%` }} />
      </div>
      <p className="text-xs text-muted-foreground">
        {full
          ? "Daily limit reached: new unsure emails get quick summaries and AI finishes them after the reset."
          : `${u.today.remaining} left · limit ${u.rpm_limit} calls per minute (sync pauses and resumes by itself)`}
        {u.today.failed > 0 && ` · ${u.today.failed} failed today`}
      </p>
    </div>
  );
}

export function AiUsageCard() {
  const [usage, setUsage] = useState<AiUsage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const member = useUser()?.role === "member"; // no meter, history or model for them

  const load = useCallback(() => {
    api<AiUsage>("/ai/usage")
      .then((u) => {
        setUsage(u);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    api<AiUsage>("/ai/usage")
      .then(setUsage)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <>
      <section className="surface grid min-w-0 gap-3 p-4">
        <h2 className="section-title flex items-center gap-2">
          <Sparkles className="size-4" /> AI usage
        </h2>
        {error && (
          <>
            <p role="alert" className="text-sm text-red-700 dark:text-red-300">
              Could not load AI usage: {error}
            </p>
            <Button variant="outline" className="h-11 w-fit md:h-8" onClick={load}>
              Retry
            </Button>
          </>
        )}
        {!usage && !error && <Skeleton className="h-20 w-full" />}
        {usage && member && <p className="text-sm text-muted-foreground">{memberAiText(usage.waiting ?? 0)}</p>}
        {usage?.demo && (
          <p className="rounded-md bg-primary/[0.06] px-3 py-2 text-xs text-muted-foreground">
            Sample data: the demo never calls Gemini, so this history is invented.
          </p>
        )}
        {usage && !member && !usage.configured && (
          <p className="text-sm text-muted-foreground">
            AI is off (no <code>GEMINI_API_KEY</code>, or <code>GEMINI_RPD_LIMIT=0</code>). Sync still works: without a key, emails the
            quick rules are unsure about are asked about in Needs review; with the limit at 0 they wait as <em>Pending</em>.
          </p>
        )}
        {usage?.configured && !member && <Meter u={usage} />}
        {usage && !member && (
          <p className="text-xs text-muted-foreground">
            Model <code>{usage.model}</code> · {usage.today.tokens_in.toLocaleString()} tokens in, {usage.today.tokens_out.toLocaleString()} out today ·
            day ends at midnight Los Angeles time
          </p>
        )}
        {usage?.last_error && !member && (
          <p className="flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" />
            <span>
              Last AI error: {usage.last_error.message.replace(/\.+$/, "")}. If this says the model is unavailable, set <code>GEMINI_MODEL</code> in the backend
              environment.
            </span>
          </p>
        )}
      </section>

      {usage && !member && (
        <ChartCard
          title="AI calls per day"
          description="Last 7 days (days end at midnight Los Angeles time)"
          table={{ columns: ["Day", "Calls", "Failed"], rows: usage.days.map((d) => [short(d.date), d.calls, d.failed]) }}
        >
          <div className="h-56" role="img" aria-label="Column chart of AI calls per day for the last 7 days">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={usage.days} margin={{ top: 20, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid vertical={false} stroke="var(--viz-grid)" />
                <XAxis dataKey="date" tickFormatter={short} tick={AXIS} axisLine={{ stroke: "var(--viz-axis)" }} tickLine={false} />
                <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
                <Tooltip
                  cursor={{ fill: "var(--viz-grid)", opacity: 0.5 }}
                  content={({ active, payload }) =>
                    active && payload?.length ? (
                      <ChartTooltip
                        title={short(payload[0].payload.date)}
                        lines={[
                          `${payload[0].payload.calls} call${payload[0].payload.calls === 1 ? "" : "s"}`,
                          `${payload[0].payload.failed} failed`,
                        ]}
                      />
                    ) : null
                  }
                />
                <Bar dataKey="calls" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={56} isAnimationActive={false}>
                  <LabelList dataKey="calls" position="top" fill="var(--viz-ink-2)" fontSize={12} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          {usage.days.every((d) => d.calls === 0) && <p className="mt-2 text-sm text-[var(--viz-ink-2)]">No AI calls in the last 7 days.</p>}
        </ChartCard>
      )}
    </>
  );
}
