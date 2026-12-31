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
import type { AiKey, AiUsage } from "@/lib/types";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const short = (iso: string) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const AXIS = { fontSize: 12, fill: "var(--viz-muted)" };

function resetsIn(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}

/** How a member's unclear mail is read: by Gemini with a key of their own, otherwise by themselves. */
export function memberAiText(waiting: number, hasKey: boolean): string {
  const [mails, them] = waiting === 1 ? ["e-mail is", "it"] : ["e-mails are", "them"];
  if (hasKey)
    return waiting
      ? `${waiting} ${mails} waiting. Gemini reads ${them} with your key at a later sync.`
      : "Gemini reads mail that ApplTrack cannot read for sure, with your key.";
  return waiting
    ? `${waiting} ${mails} waiting in Needs review. With a Gemini key of your own (Settings, AI usage), Gemini can read ${them}.`
    : "Mail that ApplTrack cannot read for sure waits in Needs review. With a Gemini key of your own, Gemini can read it.";
}

const FULL = "Daily limit reached: new unsure emails get quick summaries and AI finishes them after the reset.";
const FULL_OWN_KEY = "Daily limit reached: mail that could not be read waits in Needs review, and the app tries again after the reset.";

function Meter({ u, ownKey }: { u: AiUsage; ownKey: boolean }) {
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
          ? ownKey
            ? FULL_OWN_KEY
            : FULL
          : `${u.today.remaining} left · limit ${u.rpm_limit} calls per minute (sync pauses and resumes by itself)`}
        {(ownKey || u.today.failed > 0) && ` · ${u.today.failed} failed today`}
      </p>
    </div>
  );
}

function CallsPerDay({ days }: { days: AiUsage["days"] }) {
  return (
    <ChartCard
      title="AI calls per day"
      description="Last 7 days (days end at midnight Los Angeles time)"
      table={{ columns: ["Day", "Calls", "Failed"], rows: days.map((d) => [short(d.date), d.calls, d.failed]) }}
    >
      <div className="h-56" role="img" aria-label="Column chart of AI calls per day for the last 7 days">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={days} margin={{ top: 20, right: 8, bottom: 0, left: -16 }}>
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
      {days.every((d) => d.calls === 0) && <p className="mt-2 text-sm text-[var(--viz-ink-2)]">No AI calls in the last 7 days.</p>}
    </ChartCard>
  );
}

/** What a member sees under their key: the numbers of that key, or why there are none. */
function OwnUsage({ usage, ownKey }: { usage: AiUsage; ownKey: AiKey }) {
  if (!ownKey.saved) return <p className="text-sm text-muted-foreground">Add a key to see your usage here.</p>;
  if (!hasNumbers(usage, ownKey))
    return <p className="text-sm text-muted-foreground">Google no longer accepts your key, so there is no usage to show. Add a new key above.</p>;
  return (
    <>
      <Meter u={usage} ownKey />
      <p className="text-xs text-muted-foreground">These are the calls ApplTrack made with your key. Google shows what they cost.</p>
    </>
  );
}

const hasNumbers = (usage: AiUsage, ownKey: AiKey) => usage.configured && ownKey.saved && ownKey.state !== "refused";

/**
 * The owner's quota, or with `ownKey` that of a member's own key. Mount it anew (`key`) when that key changes: it then
 * asks again, and a late answer about the key before goes nowhere.
 */
export function AiUsageCard({ ownKey }: { ownKey?: AiKey }) {
  const [usage, setUsage] = useState<AiUsage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const member = useUser()?.role === "member"; // no model, tokens or error text for them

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
          <Sparkles className="size-4" /> {ownKey ? "Your usage" : "AI usage"}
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
        {usage && ownKey && <OwnUsage usage={usage} ownKey={ownKey} />}
        {usage && member && !ownKey && <p className="text-sm text-muted-foreground">{memberAiText(usage.waiting ?? 0, usage.configured)}</p>}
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
        {usage?.configured && !member && <Meter u={usage} ownKey={false} />}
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

      {usage && (ownKey ? hasNumbers(usage, ownKey) : !member) && <CallsPerDay days={usage.days} />}
    </>
  );
}
