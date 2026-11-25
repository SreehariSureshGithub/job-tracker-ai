"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { API_URL, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { authReady } from "@/lib/auth-ready";
import type { AwayItem, SyncStatus, SyncSummary } from "@/lib/types";

/** Opening the app syncs automatically unless the last successful sync was this recent. */
const AUTO_SYNC_AFTER_MIN = 10;

type SyncEvent =
  | { type: "start"; first_run: boolean }
  | { type: "listed"; in_mailbox: number; new: number; relevant: number; backlog?: number; total?: number }
  | { type: "ai_wait"; seconds: number; reason: "minute" | "retry" }
  | { type: "ai_resume" }
  | { type: "progress"; done: number; total: number }
  | { type: "warning"; message: string }
  | { type: "busy"; message: string }
  | { type: "error"; message: string; reconnect_required: boolean }
  | { type: "done"; summary: SyncSummary; away: AwayItem[] };

export type SyncCtx = {
  syncing: boolean;
  /** null until the number of emails to process is known */
  progress: { done: number; total: number } | null;
  firstRun: boolean;
  lastSyncAt: string | null;
  lastSummary: SyncSummary | null;
  /** replies found since the panel was last dismissed */
  away: AwayItem[];
  error: { message: string; reconnect: boolean } | null;
  warning: string | null;
  /** the AI limiter is pausing the sync: `seconds` left as of `at` (ms since epoch) */
  aiWait: { seconds: number; at: number; reason: "minute" | "retry" } | null;
  syncNow: () => void;
  dismissAway: () => Promise<void>;
};

const Ctx = createContext<SyncCtx | null>(null);

export function useSync(): SyncCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useSync must be used inside <SyncProvider>");
  return v;
}

/** Reads a Server-Sent Events body and calls `onEvent` for every `data:` message. */
async function readEvents(res: Response, onEvent: (e: SyncEvent) => void) {
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      const data = block
        .split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trim())
        .join("");
      if (data) onEvent(JSON.parse(data) as SyncEvent);
    }
  }
}

export function SyncProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const running = useRef(false);
  const [syncing, setSyncing] = useState(false);
  const [progress, setProgress] = useState<SyncCtx["progress"]>(null);
  const [firstRun, setFirstRun] = useState(false);
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null);
  const [lastSummary, setLastSummary] = useState<SyncSummary | null>(null);
  const [away, setAway] = useState<AwayItem[]>([]);
  const [error, setError] = useState<SyncCtx["error"]>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const [aiWait, setAiWait] = useState<SyncCtx["aiWait"]>(null);

  const applyStatus = useCallback((s: SyncStatus) => {
    setLastSyncAt(s.last_sync_at);
    setLastSummary(s.last_summary);
    setAway(s.away);
    return s;
  }, []);
  const loadStatus = useCallback(() => api<SyncStatus>("/sync/status").then(applyStatus), [applyStatus]);

  const celebrate = useCallback(
    (items: AwayItem[]) => {
      // Interview invites and offers deserve a moment; everything else lands quietly in the panel.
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

  const run = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    setSyncing(true);
    setProgress(null);
    setError(null);
    setWarning(null);
    try {
      await authReady;
      const res = await fetch(`${API_URL}/sync`, { method: "POST", credentials: "include" });
      if (res.status === 401) {
        window.location.replace("/login");
        return;
      }
      if (!res.ok || !res.body) throw new Error(`Sync failed (${res.status})`);
      await readEvents(res, (ev) => {
        if (ev.type === "start") setFirstRun(ev.first_run);
        else if (ev.type === "listed") setProgress({ done: 0, total: ev.total ?? ev.relevant });
        else if (ev.type === "ai_wait") setAiWait({ seconds: ev.seconds, at: Date.now(), reason: ev.reason });
        else if (ev.type === "ai_resume") setAiWait(null);
        else if (ev.type === "progress") setProgress({ done: ev.done, total: ev.total });
        else if (ev.type === "warning" || ev.type === "busy") setWarning(ev.message);
        else if (ev.type === "error") setError({ message: ev.message, reconnect: ev.reconnect_required });
        else if (ev.type === "done") {
          setLastSummary(ev.summary);
          celebrate(ev.away);
          if (ev.summary.applications_updated > 0) window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
          window.dispatchEvent(new Event(REVIEW_CHANGED)); // the sync may have added review items
        }
      });
      await loadStatus();
    } catch (e) {
      setError({ message: e instanceof Error ? e.message : "Sync failed", reconnect: false });
    } finally {
      running.current = false;
      setSyncing(false);
      setProgress(null);
      setAiWait(null);
    }
  }, [celebrate, loadStatus]);

  // On open: read the status, then sync unless a recent sync already ran.
  useEffect(() => {
    api<SyncStatus>("/sync/status")
      .then((s) => {
        applyStatus(s);
        const stale = !s.last_sync_at || Date.now() - new Date(s.last_sync_at).getTime() > AUTO_SYNC_AFTER_MIN * 60_000;
        if (!s.syncing && stale) return run();
      })
      .catch(() => {});
  }, [applyStatus, run]);

  const dismissAway = useCallback(async () => {
    setAway([]); // optimistic; restore from the server if it refuses
    try {
      await api("/sync/away/dismiss", { method: "POST" });
    } catch {
      toast.error("Could not dismiss; it will show again next time.");
      loadStatus().catch(() => {});
    }
  }, [loadStatus]);

  const value = useMemo<SyncCtx>(
    () => ({
      syncing,
      progress,
      firstRun,
      lastSyncAt,
      lastSummary,
      away,
      error,
      warning,
      aiWait,
      syncNow: () => void run(),
      dismissAway,
    }),
    [syncing, progress, firstRun, lastSyncAt, lastSummary, away, error, warning, aiWait, run, dismissAway],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
