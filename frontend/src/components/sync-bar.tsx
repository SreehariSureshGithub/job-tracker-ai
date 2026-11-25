"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Loader2, RefreshCw, TriangleAlert } from "lucide-react";

import { useSync } from "@/components/sync-provider";
import { Button, buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { cn } from "@/lib/utils";

export function timeAgo(iso: string, now: number): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  return `${Math.round(h / 24)} d ago`;
}

/** "Last synced 5 min ago", kept current. The clock is only read in timers, never while rendering/prerendering. */
function LastSynced({ iso }: { iso: string }) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const first = setTimeout(() => setNow(Date.now()), 0);
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, []);
  return <>Last synced {now === null ? "…" : timeAgo(iso, now)}</>;
}

const clock = (secs: number) => `${Math.floor(secs / 60)}:${String(Math.max(0, Math.round(secs % 60))).padStart(2, "0")}`;

/** "AI rate limit reached, resuming in 0:42": counts down between the server's updates (every few seconds). */
function AiWaitText({ wait }: { wait: { seconds: number; at: number; reason: "minute" | "retry" } }) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const left = Math.max(0, wait.seconds - (now === null ? 0 : (now - wait.at) / 1000));
  return <>{wait.reason === "minute" ? "AI rate limit reached" : "AI busy, retrying"}, resuming in {clock(left)}</>;
}

/** The one-line note about AI after a sync (spec: "Daily AI limit reached; N emails got quick summaries, ..."). */
function aiNote(summary: NonNullable<ReturnType<typeof useSync>["lastSummary"]>): string | null {
  const ai = summary.ai;
  if (!ai?.configured) return null;
  if (ai.stopped_reason) return `${ai.stopped_reason}. Mail was summarised by the quick rules instead.`;
  const left = summary.pending_left ?? 0;
  if (ai.daily_limit_hit && left > 0)
    return `Daily AI limit reached; ${left} email${left === 1 ? "" : "s"} got quick summaries, AI will finish after ${ai.resets_at_dubai} (Dubai).`;
  return null;
}

export function SyncBar() {
  const s = useSync();

  let text: React.ReactNode;
  if (s.syncing && s.aiWait) {
    text = (
      <>
        <AiWaitText wait={s.aiWait} />
        {s.progress ? ` · ${s.progress.done} of ${s.progress.total} emails` : ""}
      </>
    );
  } else if (s.syncing) {
    text = s.progress
      ? s.progress.total === 0
        ? "Nothing new to check"
        : `Syncing… ${s.progress.done} of ${s.progress.total} emails${s.firstRun ? " (first sync, this takes a minute)" : ""}`
      : "Checking Gmail…";
  } else if (s.error) {
    text = s.error.reconnect ? "Gmail needs to be reconnected." : `Sync problem: ${s.error.message}`;
  } else if (s.lastSyncAt) {
    text = <LastSynced iso={s.lastSyncAt} />;
  } else {
    text = "Not synced yet";
  }

  const review = s.lastSummary?.review_items ?? 0;
  const settled = !s.syncing && !s.error;
  const note = settled && s.lastSummary ? aiNote(s.lastSummary) : null;
  return (
    <div
      className={cn(
        "mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-3 py-2 text-sm",
        s.error && "border-red-300 bg-red-50 text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200",
      )}
    >
      <span role="status" aria-live="polite" className="flex items-center gap-2">
        {s.syncing ? (
          <Loader2 className="size-4 animate-spin" />
        ) : s.error ? (
          <TriangleAlert className="size-4" />
        ) : (
          <RefreshCw className="size-4 text-muted-foreground" />
        )}
        {text}
      </span>
      {settled && s.warning && <span className="text-amber-700 dark:text-amber-300">{s.warning}</span>}
      {settled && !s.warning && s.lastSummary?.partial && (
        <span className="text-amber-700 dark:text-amber-300">Gmail rate limit: the rest will sync next time.</span>
      )}
      {note && <span className="text-amber-700 dark:text-amber-300">{note}</span>}
      {settled && review > 0 && (
        <Link href="/review" className="inline-flex min-h-11 items-center underline underline-offset-2 md:min-h-0">
          {review} need{review === 1 ? "s" : ""} review
        </Link>
      )}
      <div className="ml-auto flex items-center gap-2">
        {s.error?.reconnect && (
          <a href={`${API_URL}/auth/login`} className={cn(buttonVariants({ variant: "outline" }), "h-11 md:h-8")}>
            Reconnect Gmail
          </a>
        )}
        <Button variant="outline" className="h-11 md:h-8" onClick={s.syncNow} disabled={s.syncing}>
          <RefreshCw className={cn(s.syncing && "animate-spin")} /> Sync now
        </Button>
      </div>
    </div>
  );
}
