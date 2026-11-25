"use client";

import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { ChartCard, ChartTooltip } from "@/components/dashboard/chart-card";

export type ChartsData = {
  per_week: { week_start: string; count: number }[];
  funnel: { stage: string; count: number }[];
  by_platform: { platform: string; total: number; replied: number; rate: number }[];
  status_breakdown: { status: string; count: number }[];
  days_to_first_reply: { average: number | null; median: number | null; sample: number; source: string };
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const short = (iso: string) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const pct = (x: number) => `${(x * 100).toFixed(x > 0 && x < 0.1 ? 1 : 0)}%`;

const AXIS = { fontSize: 12, fill: "var(--viz-muted)" };
const HOVER = { fill: "var(--viz-grid)", opacity: 0.5 };

// ---- Applications per week -------------------------------------------------------------------------------

export function WeeklyChart({ data }: { data: ChartsData["per_week"] }) {
  return (
    <ChartCard
      title="Applications per week"
      description="Weeks start on Monday (Dubai time)"
      table={{ columns: ["Week of", "Applications"], rows: data.map((d) => [short(d.week_start), d.count]) }}
    >
      <div className="h-64" role="img" aria-label="Column chart of applications sent per week">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 20, right: 8, bottom: 0, left: -16 }}>
            <CartesianGrid vertical={false} stroke="var(--viz-grid)" />
            <XAxis dataKey="week_start" tickFormatter={short} tick={AXIS} axisLine={{ stroke: "var(--viz-axis)" }} tickLine={false} />
            <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
            <Tooltip
              cursor={HOVER}
              content={({ active, payload }) =>
                active && payload?.length ? (
                  <ChartTooltip
                    title={`Week of ${short(payload[0].payload.week_start)}`}
                    lines={[`${payload[0].value} application${payload[0].value === 1 ? "" : "s"}`]}
                  />
                ) : null
              }
            />
            <Bar dataKey="count" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={56} isAnimationActive={false}>
              <LabelList dataKey="count" position="top" fill="var(--viz-ink-2)" fontSize={12} />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
}

// ---- Funnel (ordered stages: one-hue ordinal ramp) ---------------------------------------------------------

export function FunnelChart({ data }: { data: ChartsData["funnel"] }) {
  const top = data[0]?.count || 1;
  const rows = data.map((d) => ({ ...d, label: `${d.count} · ${pct(d.count / top)}` }));
  return (
    <ChartCard
      title="Status funnel"
      description="Applied → Replied → Interview → Offer, from current statuses"
      table={{ columns: ["Stage", "Applications", "% of applied"], rows: data.map((d) => [d.stage, d.count, pct(d.count / top)]) }}
    >
      <div className="h-64" role="img" aria-label="Funnel of applications by stage">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 88, bottom: 4, left: 0 }} barCategoryGap={10}>
            <XAxis type="number" hide domain={[0, top]} />
            <YAxis type="category" dataKey="stage" tick={{ ...AXIS, fill: "var(--viz-ink-2)" }} axisLine={false} tickLine={false} width={72} />
            <Tooltip
              cursor={HOVER}
              content={({ active, payload }) =>
                active && payload?.length ? (
                  <ChartTooltip title={payload[0].payload.stage} lines={[payload[0].payload.label]} />
                ) : null
              }
            />
            <Bar dataKey="count" radius={[0, 4, 4, 0]} minPointSize={3} isAnimationActive={false}>
              {rows.map((_, i) => (
                <Cell key={i} fill={`var(--ord-${i + 1})`} />
              ))}
              <LabelList dataKey="label" position="right" fill="var(--viz-ink-2)" fontSize={12} />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
}

// ---- Response rate by platform (single hue, sample size shown) -----------------------------------------------

export function PlatformChart({ data }: { data: ChartsData["by_platform"] }) {
  const rows = data.map((d) => ({ ...d, label: `${pct(d.rate)} · ${d.replied}/${d.total}` }));
  const max = Math.max(0.1, ...data.map((d) => d.rate));
  return (
    <ChartCard
      title="Response rate by platform"
      description="Share of applications that got a human reply (replied / sent)"
      table={{
        columns: ["Platform", "Sent", "Replied", "Response rate"],
        rows: data.map((d) => [d.platform, d.total, d.replied, pct(d.rate)]),
      }}
    >
      <div style={{ height: Math.max(200, rows.length * 44 + 16) }} role="img" aria-label="Bar chart of response rate by platform">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 96, bottom: 4, left: 0 }} barCategoryGap={10}>
            <XAxis type="number" hide domain={[0, max * 1.05]} />
            <YAxis type="category" dataKey="platform" tick={{ ...AXIS, fill: "var(--viz-ink-2)" }} axisLine={false} tickLine={false} width={104} />
            <Tooltip
              cursor={HOVER}
              content={({ active, payload }) =>
                active && payload?.length ? (
                  <ChartTooltip
                    title={payload[0].payload.platform}
                    lines={[`${pct(payload[0].payload.rate)} response rate`, `${payload[0].payload.replied} replies of ${payload[0].payload.total} sent`]}
                  />
                ) : null
              }
            />
            <Bar dataKey="rate" fill="var(--series-1)" radius={[0, 4, 4, 0]} minPointSize={2} isAnimationActive={false}>
              <LabelList dataKey="label" position="right" fill="var(--viz-ink-2)" fontSize={12} />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
}

// ---- Status breakdown: ranked horizontal bars, coloured by meaning (same hues as the status chips) ----------

const STATUS_COLOR: Record<string, string> = {
  "Waiting for Reply": "var(--st-waiting)",
  "Under Review": "var(--st-progress)",
  "Moved to Next Stage": "var(--st-progress-2)",
  "Interview Scheduled": "var(--st-good)",
  Offer: "var(--st-good-2)",
  Rejected: "var(--st-bad)",
  Withdrawn: "var(--st-neutral)",
  Ghosted: "var(--st-ghosted)",
};

export function StatusBars({ data }: { data: ChartsData["status_breakdown"] }) {
  const total = data.reduce((a, d) => a + d.count, 0) || 1;
  const ranked = [...data].sort((a, b) => b.count - a.count);
  const max = ranked[0]?.count || 1;
  return (
    <ChartCard
      title="Status breakdown"
      description="Ranked by count. Ghosted is computed from the no-reply threshold"
      table={{ columns: ["Status", "Applications", "Share"], rows: ranked.map((d) => [d.status, d.count, pct(d.count / total)]) }}
    >
      <ul className="grid gap-2.5" aria-label="Applications by status">
        {ranked.map((d) => (
          <li
            key={d.status}
            title={`${d.status}: ${d.count} applications (${pct(d.count / total)})`}
            className="grid grid-cols-[minmax(0,8.5rem)_1fr_auto] items-center gap-x-3 rounded-md px-1 py-0.5 hover:bg-[var(--viz-grid)]/50 sm:grid-cols-[minmax(0,10rem)_1fr_auto]"
          >
            <span className="truncate text-sm text-[var(--viz-ink-2)]">{d.status}</span>
            <span className="h-5 rounded-r bg-transparent">
              <span
                className="block h-full rounded-r-[4px]"
                style={{ width: `${Math.max((d.count / max) * 100, 1)}%`, minWidth: 4, background: STATUS_COLOR[d.status] }}
              />
            </span>
            <span className="min-w-20 text-right text-sm tabular-nums">
              {d.count} <span className="text-[var(--viz-ink-2)]">· {pct(d.count / total)}</span>
            </span>
          </li>
        ))}
      </ul>
    </ChartCard>
  );
}
