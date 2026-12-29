"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Check, Lock, Unlock } from "lucide-react";
import { toast } from "sonner";

import { ApplicationForm, changedPayload, type FormValues } from "@/components/application-form";
import { NotDelivered, StatusChip } from "@/components/status-chip";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { ApiError, api } from "@/lib/api";
import { dayKey, formatDate, formatDateTime, tidy, todayLocal } from "@/lib/format";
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

/** As in the backend: nothing suggests a third follow-up. */
const MAX_FOLLOW_UPS = 2;

const label = (f: string) => FIELD_LABEL[f] ?? f.charAt(0).toUpperCase() + f.slice(1).replace(/_/g, " ");

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "∅";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "∅";
  const s = String(v);
  return s.length > 80 ? `${s.slice(0, 80)}…` : s;
}

function Chip({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <span title={title} className="inline-flex items-center gap-1 rounded px-1.5 py-px text-[0.6875rem] font-medium bg-muted">
      {children}
    </span>
  );
}

function Timeline({ events }: { events: TimelineEvent[] | null }) {
  if (!events) return <Skeleton className="h-24 w-full" />;
  if (events.length === 0) return <p className="text-[0.8125rem] text-muted-foreground">Nothing yet. Edits, status changes and matched emails will appear here.</p>;
  return (
    <ol className="ml-1 grid gap-3 border-l pl-4">
      {events.map((e, i) => (
        <li key={i} className="relative grid gap-1 text-[0.8125rem]">
          <span className="absolute -left-[1.3125rem] top-1.5 size-2.5 rounded-full border-2 border-primary/50 bg-background" />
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
            <span className="text-[0.6875rem] tabular-nums text-muted-foreground">{formatDateTime(e.at)}</span>
          </div>
          {e.kind === "created" && <div>{e.source === "import" ? "Imported from tracker sheet" : "Application created"}</div>}
          {e.kind === "updated" && (
            <ul className="grid gap-0.5">
              {e.changes.map((c) => (
                <li key={c.field} className="[overflow-wrap:anywhere]">
                  <span className="font-medium">{label(c.field)}:</span>{" "}
                  <span className="text-muted-foreground">{show(c.from)}</span> → {show(c.to)}
                </li>
              ))}
            </ul>
          )}
          {e.kind === "email" && (
            <div>
              {e.subject && <div className="font-medium [overflow-wrap:anywhere]">{e.subject}</div>}
              {e.summary && <div className="line-clamp-4 text-xs text-muted-foreground">{e.summary}</div>}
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
        <div role="alert" className="surface p-10 text-center">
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

  const reply = tidy(app.latest_reply_summary);
  const changedBy = ACTOR[app.updated_by];

  return (
    <div className="grid grid-cols-1 gap-4">
      <Link href="/applications" className="inline-flex min-h-11 w-fit items-center gap-1 text-[0.8125rem] text-muted-foreground hover:text-foreground md:min-h-0">
        <ArrowLeft className="size-4" /> Applications
      </Link>

      {/* Header card */}
      <section className="surface grid gap-4 p-4 md:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="font-mono text-[0.6875rem] text-muted-foreground">
              {app.app_code} · {app.platform}
              {app.location ? ` · ${app.location}` : ""}
            </p>
            <h1 className="page-title mt-0.5 [overflow-wrap:anywhere]">{app.company}</h1>
            <p className="text-[0.8125rem] text-muted-foreground">{app.role}</p>
          </div>
          <span className="flex flex-wrap items-center gap-1.5">
            {app.undelivered && <NotDelivered className="text-xs" />}
            <StatusChip status={app.display_status} className="text-xs" />
          </span>
        </div>

        {app.undelivered && (
          <p className="rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-800 dark:text-red-200">
            The application e-mail came back as undeliverable. Check the address and send it again.
          </p>
        )}

        {app.is_ghosted && app.status !== "Ghosted" && (
          <p className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200">
            No reply for 21+ days since the last update, so this shows as Ghosted. The stored status is still “{app.status}”.
          </p>
        )}

        {reply && (
          <div className="rounded-md border-l-2 border-primary/50 bg-muted/40 px-3 py-2">
            <div className="meta mb-0.5">Latest reply</div>
            <p className="text-[0.8125rem] leading-snug">{reply}</p>
          </div>
        )}

        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 border-t pt-3 text-[0.8125rem] sm:grid-cols-4">
          <div>
            <dt className="meta">Applied</dt>
            <dd className="font-medium tabular-nums">{formatDate(app.date_applied)}</dd>
          </div>
          <div>
            <dt className="meta">Follow-ups</dt>
            <dd className="font-medium tabular-nums">
              {app.follow_up_count}
              {app.last_follow_up_date && <span className="font-normal text-muted-foreground"> · last {formatDate(app.last_follow_up_date)}</span>}
            </dd>
          </div>
          <div>
            <dt className="meta">Interview</dt>
            <dd className="font-medium tabular-nums">{app.interview_at ? formatDateTime(app.interview_at) : "—"}</dd>
          </div>
          <div>
            <dt className="meta">Last changed</dt>
            <dd className="font-medium">
              {changedBy.icon} {changedBy.label} <span className="font-normal text-muted-foreground">· {formatDate(dayKey(app.updated_at))}</span>
            </dd>
          </div>
        </dl>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t pt-3">
          <label className="flex min-h-11 items-center gap-2 text-[0.8125rem] md:min-h-8">
            <Switch
              checked={app.status_locked}
              disabled={saving}
              onCheckedChange={(checked) => patch({ status_locked: checked }, checked ? "Status locked" : "Status unlocked")}
              aria-label="Lock status"
            />
            {app.status_locked ? <Lock className="size-3.5" /> : <Unlock className="size-3.5 text-muted-foreground" />}
            {app.status_locked ? "Status locked: automation cannot change it" : "Status unlocked"}
          </label>
          <span className="ml-auto">
            {app.follow_up_count >= MAX_FOLLOW_UPS ? (
              <span className="meta">Both follow-ups sent</span>
            ) : (
              <LogFollowUp
                disabled={saving}
                next={app.follow_up_count + 1}
                onConfirm={() => patch({ follow_up_count: app.follow_up_count + 1, last_follow_up_date: todayLocal() }, "Follow-up logged")}
              />
            )}
          </span>
        </div>
      </section>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <section className="surface grid gap-3 p-4 md:p-5">
          <h2 className="section-title">Details</h2>
          <ApplicationForm
            key={app.updated_at}
            mode="edit"
            initial={app}
            submitting={saving}
            submitLabel="Save changes"
            onSubmit={(v: FormValues) => patch(changedPayload(v, app), "Saved")}
          />
          {app.gmail_thread_ids.length > 0 && (
            <div className="grid gap-1.5 border-t pt-3">
              <span className="meta">Gmail threads (read-only)</span>
              <div className="flex flex-wrap gap-1.5">
                {app.gmail_thread_ids.map((t) => (
                  <code key={t} className="rounded bg-muted px-1.5 py-0.5 text-[0.6875rem]">
                    {t}
                  </code>
                ))}
              </div>
            </div>
          )}
        </section>

        <section className="surface grid gap-3 p-4 xl:sticky xl:top-16">
          <h2 className="section-title">Timeline</h2>
          <Timeline events={events} />
        </section>
      </div>
    </div>
  );
}

/** Two clicks so a stray tap cannot add a follow-up. */
function LogFollowUp({ disabled, next, onConfirm }: { disabled: boolean; next: number; onConfirm: () => void }) {
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(false), 5000);
    return () => clearTimeout(t);
  }, [confirming]);
  if (!confirming)
    return (
      <Button variant="outline" size="sm" className="h-11 md:h-8" disabled={disabled} onClick={() => setConfirming(true)}>
        Log follow-up
      </Button>
    );
  return (
    <span className="flex items-center gap-1">
      <Button
        size="sm"
        className="h-11 md:h-8"
        disabled={disabled}
        onClick={() => {
          setConfirming(false);
          onConfirm();
        }}
      >
        <Check /> Record #{next}
      </Button>
      <Button variant="ghost" size="sm" className="h-11 md:h-8" onClick={() => setConfirming(false)}>
        Cancel
      </Button>
    </span>
  );
}
