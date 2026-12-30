"use client";

import { useRef, useState } from "react";
import { CheckCircle2 } from "lucide-react";

import { useSync } from "@/components/sync-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatDate, todayLocal } from "@/lib/format";
import type { ImportRun, SyncJob, Welcome } from "@/lib/types";

const DAYS = [30, 60, 90] as const;

/** The same limits the server keeps: at most a year back, nothing in the future. */
function yearBack(): Welcome["import_limits"] {
  const today = todayLocal();
  const earliest = new Date(Date.parse(today) - 365 * 86_400_000).toISOString().slice(0, 10);
  return { today, earliest, default_days: 90 };
}

function Progress() {
  const s = useSync();
  const p = s.progress;
  let text = p && p.total > 0 ? `Reading e-mail ${p.done} of ${p.total}…` : "Looking through your Gmail…";
  if (s.queued) text = "Your import starts in a moment.";
  else if (s.aiWait) text = "Gemini is busy for a moment. The import goes on by itself.";
  return (
    <div className="grid gap-2">
      <p role="status" className="text-sm tabular-nums">
        {text}
      </p>
      <div
        role="progressbar"
        aria-label="Import"
        aria-valuemin={0}
        aria-valuemax={p?.total || undefined}
        aria-valuenow={p?.total ? p.done : undefined}
        className="h-2.5 overflow-hidden rounded-full bg-muted"
      >
        <div
          className={p?.total ? "h-full rounded-full bg-primary transition-[width]" : "wake-stripes h-full w-full rounded-full bg-primary/50"}
          style={p?.total ? { width: `${(100 * p.done) / p.total}%` } : undefined}
        />
      </div>
      <p className="meta">You can close this page. The import goes on without it.</p>
    </div>
  );
}

function Choose({ limits, again, onStarted }: { limits: Welcome["import_limits"]; again: boolean; onStarted: () => void }) {
  const { adopt } = useSync();
  const [choice, setChoice] = useState<number | "date">(limits.default_days);
  const [since, setSince] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setFailure(null);
    if (choice === "date" && (!since || since < limits.earliest || since > limits.today)) {
      return setFailure(`Choose a date between ${formatDate(limits.earliest)} and ${formatDate(limits.today)}.`);
    }
    setBusy(true);
    try {
      const r = await api<{ job: SyncJob; import: ImportRun }>("/import", {
        method: "POST",
        body: choice === "date" ? { since } : { days: choice },
      });
      void adopt(r.job, r.import);
      onStarted();
    } catch (err) {
      setFailure((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const option = "flex min-h-11 cursor-pointer items-center gap-2.5 text-sm md:min-h-8";
  const radio = "size-5 shrink-0 accent-[var(--primary)] md:size-4";
  return (
    <form onSubmit={start} noValidate className="grid gap-2">
      <fieldset className="grid">
        <legend className="mb-1 text-sm font-medium">How far back?</legend>
        {DAYS.map((d) => (
          <label key={d} className={option}>
            <input type="radio" name="import-from" className={radio} checked={choice === d} onChange={() => setChoice(d)} />
            The last {d} days
          </label>
        ))}
        <label className={option}>
          <input type="radio" name="import-from" className={radio} checked={choice === "date"} onChange={() => setChoice("date")} />
          From a date I choose
        </label>
      </fieldset>
      {choice === "date" && (
        <Input
          type="date"
          aria-label="Import mail from this date"
          min={limits.earliest}
          max={limits.today}
          value={since}
          onChange={(e) => setSince(e.target.value)}
          className="w-full max-w-52"
        />
      )}
      {failure && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {failure}
        </p>
      )}
      <Button type="submit" variant={again ? "outline" : "default"} className="w-fit" disabled={busy} focusableWhenDisabled>
        {busy ? "Starting…" : "Start import"}
      </Button>
    </form>
  );
}

/**
 * Import older mail: in the welcome steps and in Settings. The sync provider around it does the following of the job, so
 * a page opened again shows the same progress.
 */
export function ImportCard({ limits }: { limits?: Welcome["import_limits"] }) {
  const { syncing, importRun, error, syncNow } = useSync();
  const card = useRef<HTMLDivElement>(null);
  // the button that starts the import goes away with the form: the focus stays with the card
  const stay = () => card.current?.focus();
  const open = !!importRun && !importRun.finished_at;
  let body: React.ReactNode;
  if (syncing && open) body = <Progress />;
  else if (syncing) body = <p role="status" className="text-sm text-muted-foreground">A sync is running. You can import mail when it has finished.</p>;
  else
    body = (
      <>
        {open && (
          <div className="grid gap-2 rounded-md bg-muted p-3 text-sm">
            <p>The import from {formatDate(importRun.since)} is not finished yet. Nothing is added twice when it goes on.</p>
            {error && (
              <p role="alert" className="text-red-700 dark:text-red-300">
                {error.message}
              </p>
            )}
            <Button className="w-fit" onClick={() => (stay(), void syncNow())}>
              Continue the import
            </Button>
          </div>
        )}
        {importRun?.finished_at && (
          <p role="status" className="flex items-start gap-2 text-sm">
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <span>Your mail since {formatDate(importRun.since)} has been imported.</span>
          </p>
        )}
        <Choose limits={limits ?? yearBack()} again={!!importRun} onStarted={stay} />
      </>
    );
  return (
    <div ref={card} tabIndex={-1} className="-m-1.5 grid gap-3 rounded-md p-1.5 outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
      {body}
    </div>
  );
}
