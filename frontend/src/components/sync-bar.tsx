"use client";

import { useEffect, useState } from "react";
import { Info, RefreshCw, TriangleAlert, X } from "lucide-react";
import { toast } from "sonner";

import { memberAiText } from "@/components/ai-usage-card";
import { useJoining, useUser } from "@/components/auth-gate";
import { useSettings } from "@/components/settings-context";
import { useSync } from "@/components/sync-provider";
import { buttonVariants } from "@/components/ui/button";
import { clockTime, zoneLabel } from "@/lib/format";
import { connectUrl } from "@/lib/gmail-status";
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

const QUEUED = "Your sync starts in a moment.";

/** "Synced 5 min ago", kept current. The clock is only read in timers, never while rendering/prerendering. */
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
  return <>Synced {now === null ? "…" : timeAgo(iso, now)}</>;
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
    {
    const after = ai.resets_at ? ` after ${clockTime(ai.resets_at)} (${zoneLabel()})` : " later";
    return `Daily AI limit reached; ${left} email${left === 1 ? "" : "s"} got quick summaries, AI will finish${after}.`;
  }
  return null;
}

/** Header control: sync state as one quiet line plus the Sync button (icon-only on phones). */
export function SyncStatus() {
  const s = useSync();
  const settings = useSettings();

  async function sync() {
    if (await s.syncNow()) return;
    toast("Gmail is not connected.", { action: { label: "Open settings", onClick: () => settings.open("gmail") } });
  }

  let text: React.ReactNode;
  if (s.offline) text = "Gmail not connected";
  else if (s.syncing && s.queued) text = QUEUED;
  else if (s.syncing && s.aiWait) text = <AiWaitText wait={s.aiWait} />;
  else if (s.syncing)
    text = s.progress ? (s.progress.total === 0 ? "Nothing new" : `Syncing ${s.progress.done} of ${s.progress.total}`) : "Checking Gmail…";
  else if (s.error) text = s.error.reconnect ? "Gmail needs reconnecting" : "Sync problem";
  else if (s.lastSyncAt) text = <LastSynced iso={s.lastSyncAt} />;
  else text = "Not synced yet";
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <button
        type="button"
        onClick={() => void sync()}
        disabled={s.syncing}
        aria-label={s.syncing ? "Syncing" : "Sync now"}
        title="Sync now"
        className="inline-flex size-11 shrink-0 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-70 md:size-8"
      >
        <RefreshCw className={cn("size-[1.0625rem]", s.syncing && "animate-spin text-primary")} />
      </button>
      <span role="status" aria-live="polite" className={cn("hidden truncate text-xs md:inline", s.error ? "text-red-600 dark:text-red-400" : "text-muted-foreground")}>
        {text}
      </span>
    </div>
  );
}

/** A slim banner under the header, only when something needs saying (errors, AI limits, partial syncs). */
export function SyncNotice() {
  const s = useSync();
  const [hidden, setHidden] = useState<string | null>(null);
  const member = useUser()?.role === "member";
  // with this backend a member's unread mail is in Needs review, where they can answer it: it waits for nothing else
  const asks = useJoining() && member;
  let message: string | null = null;
  let tone: "error" | "warn" | "info" = "warn";
  if (s.offline) message = null; // also nothing from an old sync's summary
  else if (s.error) {
    tone = "error";
    message = s.error.reconnect ? "Gmail needs to be reconnected before the next sync." : `Sync problem: ${s.error.message}`;
  } else if (!s.syncing && s.warning) message = s.warning;
  else if (!s.syncing && s.lastSummary?.partial) message = "Gmail rate limit: the rest will sync next time.";
  else if (!s.syncing && asks) {
    const ai = s.lastSummary?.ai;
    if (ai?.configured && (ai.stopped_reason || ai.daily_limit_hit)) {
      tone = "info";
      message = "Gemini could not read everything this time. What is left is in Needs review.";
    }
  } else if (!s.syncing && member && s.aiWaiting > 0) {
    tone = "info"; // nothing is wrong; and with a key of their own the count is 0
    message = memberAiText(s.aiWaiting, false);
  } else if (!s.syncing && s.lastSummary) message = aiNote(s.lastSummary);
  // on phones the header has no room for progress text, so show it here while syncing
  let progress: string | null = null;
  if (!s.offline && s.syncing) {
    if (s.queued) progress = QUEUED;
    else if (s.progress && s.progress.total > 0) progress = `Syncing ${s.progress.done} of ${s.progress.total} e-mails…`;
  }

  return (
    <>
      {progress && <div className="border-b bg-primary/5 px-4 py-1.5 text-xs text-primary md:hidden">{progress}</div>}
      {message && hidden !== message && (
        <div
          role={tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 border-b px-4 py-2 text-xs md:px-6",
            tone === "error" && "bg-red-50 text-red-800 dark:bg-red-950/60 dark:text-red-200",
            tone === "warn" && "bg-amber-50 text-amber-900 dark:bg-amber-950/50 dark:text-amber-200",
            tone === "info" && "bg-muted/60 text-foreground",
          )}
        >
          {tone === "info" ? <Info className="size-3.5 shrink-0 text-muted-foreground" /> : <TriangleAlert className="size-3.5 shrink-0" />}
          <span className="min-w-0 flex-1">{message}</span>
          {s.error?.reconnect && (
            <a href={connectUrl(s.gmail)} className={cn(buttonVariants({ variant: "outline", size: "sm" }), "h-11 bg-background md:h-7")}>
              Reconnect Gmail
            </a>
          )}
          <button type="button" aria-label="Dismiss" className="inline-flex size-11 items-center justify-center rounded md:size-6" onClick={() => setHidden(message)}>
            <X className="size-3.5" />
          </button>
        </div>
      )}
    </>
  );
}
