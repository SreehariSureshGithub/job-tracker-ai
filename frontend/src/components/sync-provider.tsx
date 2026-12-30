"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { ApiError, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { type GmailLink, gmailSyncFinished, notConnected, setGmailLink, useGmail } from "@/lib/gmail-status";
import type { AwayItem, ImportRun, SyncGmail, SyncJob, SyncStatus, SyncSummary } from "@/lib/types";

/** Opening the app syncs automatically unless the last successful sync was this recent. */
const AUTO_SYNC_AFTER_MIN = 10;
/** While a sync runs on the server, its progress is read this often. */
const POLL_MS = 2000;

export type SyncCtx = {
  syncing: boolean;
  /** null until the number of emails to process is known */
  progress: { done: number; total: number } | null;
  firstRun: boolean;
  /** the sync waits for its turn on the server */
  queued: boolean;
  /** e-mails waiting because this person has no AI; 0 when there is AI */
  aiWaiting: number;
  lastSyncAt: string | null;
  lastSummary: SyncSummary | null;
  error: { message: string; reconnect: boolean } | null;
  warning: string | null;
  /** the AI limiter is pausing the sync: `seconds` left as of `at` (ms since epoch) */
  aiWait: { seconds: number; at: number; reason: "minute" | "retry" } | null;
  /** null with a backend that cannot disconnect Gmail yet */
  gmail: GmailLink | null;
  /** disconnected or never connected: nothing to sync, and nothing to warn about */
  offline: boolean;
  /** resolves to false when the server answered that Gmail is not connected */
  syncNow: () => Promise<boolean>;
  /** the latest import of older mail; undefined until the server has said */
  importRun: ImportRun | null | undefined;
  /** follow the sync that POST /import started */
  adopt: (job: SyncJob, importRun: ImportRun) => Promise<void>;
};

const Ctx = createContext<SyncCtx | null>(null);

export function useSync(): SyncCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useSync must be used inside <SyncProvider>");
  return v;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * The sync runs on the server as a background job (it carries on if this tab closes). POST /sync starts it, then this
 * provider reads /sync/status every 2 s and shows the job's progress, rate-limit pause and outcome.
 * Without `auto` (the welcome steps) opening the page starts nothing but the rest of an unfinished import.
 */
export function SyncProvider({ children, auto = true }: { children: React.ReactNode; auto?: boolean }) {
  const router = useRouter();
  const watching = useRef<string | null>(null); // the job id being followed
  const handled = useRef<Set<string>>(new Set()); // finished jobs whose outcome has been shown
  const catchingUp = useRef(false); // connected again, and reminders are held back until a sync runs through
  const [syncing, setSyncing] = useState(false);
  const [progress, setProgress] = useState<SyncCtx["progress"]>(null);
  const [firstRun, setFirstRun] = useState(false);
  const [queued, setQueued] = useState(false);
  const [aiWaiting, setAiWaiting] = useState(0);
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null);
  const [lastSummary, setLastSummary] = useState<SyncSummary | null>(null);
  const [error, setError] = useState<SyncCtx["error"]>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const [aiWait, setAiWait] = useState<SyncCtx["aiWait"]>(null);
  const [importRun, setImportRun] = useState<SyncCtx["importRun"]>(undefined);
  const { link } = useGmail();
  const offline = notConnected(link);
  // what the page still holds from before a disconnect is dropped, so it does not come back after connecting again
  if (offline && (error || warning || lastSummary)) {
    setError(null);
    setWarning(null);
    setLastSummary(null);
  }

  const celebrate = useCallback(
    (items: AwayItem[]) => {
      // Interview invites and offers deserve a moment; everything else lands quietly in the notifications bell.
      const big = items.filter(
        (i) => i.classification === "Interview" || i.status_to === "Interview Scheduled" || i.status_to === "Offer",
      );
      for (const i of big.slice(0, 3)) {
        const offer = i.status_to === "Offer";
        toast.success(`${offer ? "🎉 Offer" : "🎉 Interview"}: ${i.company ?? i.subject}`, {
          description: i.summary || undefined,
          duration: 10000,
          action: i.app_code ? { label: "Open", onClick: () => router.push(`/applications/${i.app_code}`) } : undefined,
        });
      }
    },
    [router],
  );

  /** Show a job's current state; returns true once it has finished. */
  const show = useCallback(
    (job: SyncJob): boolean => {
      setFirstRun(job.first_run);
      setQueued(job.running && !!job.queued);
      setProgress(job.progress);
      setWarning(job.warning);
      setAiWait(job.ai_wait ? { seconds: job.ai_wait.seconds, at: Date.now(), reason: job.ai_wait.reason } : null);
      if (job.running) return false;
      if (!handled.current.has(job.id)) {
        handled.current.add(job.id);
        if (job.error) setError({ message: job.error.message, reconnect: job.error.reconnect_required });
        if (job.summary) {
          setLastSummary(job.summary);
          if (auto) celebrate(job.away); // the welcome steps end with their own summary
          // after the catch-up sync, follow-ups and "Ghosted" move again even if no application changed
          const resumed = gmailSyncFinished() || catchingUp.current;
          catchingUp.current = false;
          if (resumed || job.summary.applications_updated > 0) window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
          window.dispatchEvent(new Event(REVIEW_CHANGED)); // the sync may have added review items
        }
      }
      return true;
    },
    [auto, celebrate],
  );

  const applyStatus = useCallback((s: SyncStatus) => {
    setLastSyncAt(s.last_sync_at);
    setImportRun(s.import ?? null);
    setAiWaiting(s.ai && !s.ai.available ? s.ai.waiting : 0);
    setLastSummary(notConnected(s.gmail?.state) ? null : s.last_summary);
    if (s.gmail) setGmailLink(s.gmail.state);
    if (s.gmail?.first_sync_pending) catchingUp.current = true;
    return s;
  }, []);

  /** Follow a job on the server until it finishes (or the server forgets it, e.g. after a restart). */
  const follow = useCallback(
    async (jobId: string) => {
      if (watching.current) return;
      watching.current = jobId;
      setSyncing(true);
      try {
        for (let misses = 0; ; ) {
          await sleep(POLL_MS);
          let s: SyncStatus;
          try {
            s = await api<SyncStatus>("/sync/status");
          } catch (e) {
            // A brief network blip or a waking server: keep trying for a while before giving up.
            if (e instanceof ApiError && e.status === 401) return;
            if (++misses >= 15) throw e;
            continue;
          }
          misses = 0;
          applyStatus(s);
          if (!s.job || s.job.id !== jobId) {
            if (notConnected(s.gmail?.state)) return; // disconnected meanwhile: stopped, not interrupted
            setError({ message: "The sync was interrupted (the server restarted). It continues on the next sync.", reconnect: false });
            return;
          }
          if (show(s.job)) return;
        }
      } catch (e) {
        setError({ message: e instanceof Error ? e.message : "Lost touch with the sync", reconnect: false });
      } finally {
        watching.current = null;
        setSyncing(false);
        setQueued(false);
        setProgress(null);
        setAiWait(null);
      }
    },
    [applyStatus, show],
  );

  const run = useCallback(async () => {
    if (watching.current) return true;
    setError(null);
    setWarning(null);
    setProgress(null);
    setSyncing(true);
    try {
      const { job, gmail } = await api<{ started: boolean; job: SyncJob; gmail?: SyncGmail }>("/sync", { method: "POST" });
      if (gmail) setGmailLink(gmail.state);
      if (notConnected(gmail?.state)) {
        setSyncing(false);
        return false;
      }
      show(job);
      if (job.running) await follow(job.id);
      else {
        setSyncing(false);
        await api<SyncStatus>("/sync/status").then(applyStatus);
      }
    } catch (e) {
      setSyncing(false);
      setError({ message: e instanceof Error ? e.message : "Sync failed", reconnect: false });
    }
    return true;
  }, [applyStatus, follow, show]);

  const adopt = useCallback(
    async (job: SyncJob, started: ImportRun) => {
      setError(null);
      setWarning(null);
      setImportRun(started);
      show(job);
      if (job.running) await follow(job.id);
      else await api<SyncStatus>("/sync/status").then(applyStatus).catch(() => {});
    },
    [applyStatus, follow, show],
  );

  // On open: read the status; follow a sync that is already running, otherwise sync unless one ran recently.
  useEffect(() => {
    api<SyncStatus>("/sync/status")
      .then((s) => {
        applyStatus(s);
        if (s.job && !s.job.running) handled.current.add(s.job.id); // finished before this page opened
        if (notConnected(s.gmail?.state)) return;
        if (s.last_error && !(s.job && s.job.running)) setError({ message: s.last_error.message, reconnect: false });
        if (s.job?.running) {
          show(s.job);
          return follow(s.job.id);
        }
        const stale = !s.last_sync_at || Date.now() - new Date(s.last_sync_at).getTime() > AUTO_SYNC_AFTER_MIN * 60_000;
        // just connected again: catch up now, however recent the last sync was. An import that was cut short goes on.
        const due = (auto && (stale || s.gmail?.first_sync_pending)) || (s.import && !s.import.finished_at);
        if (!s.syncing && due) return run().then(() => {});
      })
      .catch(() => setImportRun((known) => known ?? null)); // unread: the import step offers a start all the same
  }, [auto, applyStatus, follow, run, show]);

  const value = useMemo<SyncCtx>(
    () => ({
      syncing,
      progress,
      firstRun,
      queued,
      aiWaiting,
      lastSyncAt,
      lastSummary,
      error,
      warning,
      aiWait,
      gmail: link,
      offline,
      syncNow: run,
      importRun,
      adopt,
    }),
    [syncing, progress, firstRun, queued, aiWaiting, lastSyncAt, lastSummary, error, warning, aiWait, link, offline, run, importRun, adopt],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
