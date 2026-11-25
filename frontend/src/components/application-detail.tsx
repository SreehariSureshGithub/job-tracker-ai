"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Lock, Unlock } from "lucide-react";
import { toast } from "sonner";

import { ApplicationForm, changedPayload, type FormValues } from "@/components/application-form";
import { StatusChip } from "@/components/status-chip";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { ApiError, api } from "@/lib/api";
import { formatDate, formatDateTime, todayLocal } from "@/lib/format";
import type { Actor, Application, TimelineEvent } from "@/lib/types";

const ACTOR: Record<Actor, { icon: string; label: string }> = {
  claude: { icon: "🤖", label: "Claude" },
  app: { icon: "⚙️", label: "App" },
  user: { icon: "✋", label: "You" },
};

const SOURCE: Record<string, { icon: string; label: string }> = {
  ai: { icon: "✨", label: "AI" },
  rules: { icon: "⚡", label: "Quick" },
  pending: { icon: "⏳", label: "Pending" },
};

const FIELD_LABEL: Record<string, string> = {
  date_applied: "Date applied",
  last_update_date: "Last update",
  latest_reply_summary: "Reply summary",
  job_ref: "Job ref",
  follow_up_count: "Follow-ups",
  last_follow_up_date: "Last follow-up",
  status_locked: "Status lock",
  gmail_thread_ids: "Gmail threads",
  interview_at: "Interview time",
};

const label = (f: string) => FIELD_LABEL[f] ?? f.charAt(0).toUpperCase() + f.slice(1).replace(/_/g, " ");

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "∅";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "∅";
  const s = String(v);
  return s.length > 80 ? `${s.slice(0, 80)}…` : s;
}

function Chip({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <span title={title} className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs font-medium">
      {children}
    </span>
  );
}

function Timeline({ events }: { events: TimelineEvent[] | null }) {
  if (!events) return <Skeleton className="h-24 w-full" />;
  if (events.length === 0) return <p className="text-sm text-muted-foreground">No activity yet.</p>;
  return (
    <ol className="grid gap-3 border-l pl-4">
      {events.map((e, i) => (
        <li key={i} className="relative grid gap-1 text-sm">
          <span className="absolute -left-[21px] top-1.5 size-2.5 rounded-full border bg-background" />
          <div className="flex flex-wrap items-center gap-2">
            {e.kind === "email" ? (
              <>
                <Chip>{e.direction === "out" ? "📤 Sent" : `✉️ ${e.classification ?? "Email"}`}</Chip>
                {e.direction !== "out" && e.summary_source && (
                  <Chip>
                    {SOURCE[e.summary_source].icon} {SOURCE[e.summary_source].label}
                  </Chip>
                )}
              </>
            ) : (
              <Chip>
                {ACTOR[e.actor].icon} {ACTOR[e.actor].label}
              </Chip>
            )}
            <span className="text-xs text-muted-foreground">{formatDateTime(e.at)}</span>
          </div>
          {e.kind === "created" && <div>Application created</div>}
          {e.kind === "updated" && (
            <ul className="grid gap-0.5">
              {e.changes.map((c) => (
                <li key={c.field}>
                  <span className="font-medium">{label(c.field)}:</span>{" "}
                  <span className="text-muted-foreground">{show(c.from)}</span> → {show(c.to)}
                </li>
              ))}
            </ul>
          )}
          {e.kind === "email" && (
            <div>
              {e.subject && <div className="font-medium">{e.subject}</div>}
              {e.summary && <div className="text-muted-foreground">{e.summary}</div>}
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

export function ApplicationDetail() {
  const { code } = useParams<{ code: string }>();
  const [app, setApp] = useState<Application | null>(null);
  const [events, setEvents] = useState<TimelineEvent[] | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [saving, setSaving] = useState(false);

  const loadTimeline = useCallback(() => {
    api<{ events: TimelineEvent[] }>(`/applications/${code}/timeline`)
      .then((r) => setEvents(r.events))
      .catch(() => setEvents([]));
  }, [code]);

  useEffect(() => {
    api<Application>(`/applications/${code}`)
      .then(setApp)
      .catch((e: ApiError) => setError({ status: e.status ?? 0, message: e.message }));
    loadTimeline();
  }, [code, loadTimeline]);

  /** Send only the changed columns; the server rejects if the row changed since we loaded it. */
  async function patch(changes: Record<string, unknown>, successMsg: string) {
    if (!app) return;
    setSaving(true);
    try {
      const updated = await api<Application>(`/applications/${app.app_code}`, {
        method: "PATCH",
        body: { ...changes, expected_updated_at: app.updated_at },
      });
      setApp(updated);
      toast.success(successMsg);
      loadTimeline();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const current = (e.detail as { current?: Application })?.current;
        if (current) setApp(current);
        loadTimeline();
        toast.error("Changed elsewhere (e.g. by Claude). Reloaded the latest version — your edits were not saved.");
      } else {
        toast.error((e as Error).message);
      }
    } finally {
      setSaving(false);
    }
  }

  if (error)
    return (
      <div className="grid gap-3">
        <Link href="/applications" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" /> Applications
        </Link>
        <div role="alert" className="rounded-lg border border-dashed p-10 text-center">
          <p className="font-medium">{error.status === 404 ? `No application ${code}` : "Could not load this application"}</p>
          <p className="mt-1 text-sm text-muted-foreground">{error.message}</p>
        </div>
      </div>
    );

  if (!app)
    return (
      <div className="grid gap-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-96 w-full" />
      </div>
    );

  return (
    <div className="grid gap-6">
      <div className="grid gap-3">
        <Link href="/applications" className="inline-flex min-h-11 items-center gap-1 text-sm text-muted-foreground hover:text-foreground md:min-h-0">
          <ArrowLeft className="size-4" /> Applications
        </Link>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="font-mono text-xs text-muted-foreground">{app.app_code}</p>
            <h1 className="text-2xl font-semibold">{app.company}</h1>
            <p className="text-muted-foreground">{app.role}</p>
          </div>
          <StatusChip status={app.display_status} className="text-sm" />
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border p-3 text-sm">
          <label className="flex min-h-11 items-center gap-2 md:min-h-8">
            <Switch
              checked={app.status_locked}
              disabled={saving}
              onCheckedChange={(checked) => patch({ status_locked: checked }, checked ? "Status locked" : "Status unlocked")}
              aria-label="Lock status"
            />
            {app.status_locked ? <Lock className="size-4" /> : <Unlock className="size-4" />}
            {app.status_locked ? "Status locked: automation cannot change it" : "Status unlocked"}
          </label>
          <div className="flex items-center gap-3">
            <span>
              Follow-ups: <strong>{app.follow_up_count}</strong>
              {app.last_follow_up_date && <span className="text-muted-foreground"> (last {formatDate(app.last_follow_up_date)})</span>}
            </span>
            <Button
              variant="outline"
              disabled={saving}
              onClick={() => patch({ follow_up_count: app.follow_up_count + 1, last_follow_up_date: todayLocal() }, "Follow-up logged")}
            >
              Log follow-up
            </Button>
          </div>
          <span className="text-muted-foreground">
            Last changed by {ACTOR[app.updated_by].icon} {ACTOR[app.updated_by].label}, {formatDateTime(app.updated_at)}
          </span>
        </div>
        {app.is_ghosted && app.status !== "Ghosted" && (
          <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
            No reply for 21+ days since the last update, so this is shown as Ghosted. The stored status is still “{app.status}”.
          </p>
        )}
      </div>

      <section className="grid gap-3">
        <h2 className="text-lg font-semibold">Details</h2>
        <ApplicationForm
          key={app.updated_at}
          mode="edit"
          initial={app}
          submitting={saving}
          submitLabel="Save changes"
          onSubmit={(v: FormValues) => patch(changedPayload(v, app), "Saved")}
        />
        {app.gmail_thread_ids.length > 0 && (
          <div className="grid gap-1.5">
            <span className="text-sm font-medium">Gmail threads (read-only)</span>
            <div className="flex flex-wrap gap-1.5">
              {app.gmail_thread_ids.map((t) => (
                <code key={t} className="rounded bg-muted px-1.5 py-0.5 text-xs">
                  {t}
                </code>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="grid gap-3">
        <h2 className="text-lg font-semibold">Timeline</h2>
        <Timeline events={events} />
      </section>
    </div>
  );
}
