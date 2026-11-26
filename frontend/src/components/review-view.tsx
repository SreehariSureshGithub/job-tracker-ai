"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Check, CircleCheckBig, Search, X } from "lucide-react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED, useAddApplication } from "@/components/add-application";
import { StatusChip } from "@/components/status-chip";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { formatDate, formatDateTime, tidy, todayLocal } from "@/lib/format";
import type { Application, ListResponse, ReviewApp, ReviewItem, ReviewList, ReviewType } from "@/lib/types";

const SECTIONS: { type: ReviewType; title: string; help: string }[] = [
  { type: "new_application", title: "Detected applications", help: "Confirmations or application e-mails you sent that match no application." },
  { type: "unmatched_email", title: "Unmatched e-mails", help: "Job-related mail the sync could not tie to one application." },
  { type: "blocked_status_change", title: "Status changes waiting for you", help: "The sync was not allowed to make these (locked or set by you or Claude)." },
  { type: "conflict", title: "Conflicts", help: "The application changed while the sync was writing to it." },
];

const SOURCE: Record<string, string> = { ai: "✨ AI", rules: "⚡ Quick", pending: "⏳ Pending" };

function notify() {
  window.dispatchEvent(new Event(REVIEW_CHANGED));
  window.dispatchEvent(new Event(APPLICATIONS_CHANGED));
}

function AppChip({ a }: { a: ReviewApp }) {
  return (
    <Link
      href={`/applications/${a.app_code}`}
      className="inline-flex min-h-11 max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-md border bg-background px-2.5 py-1 text-[0.8125rem] transition-colors hover:bg-accent md:min-h-0"
    >
      <span className="font-mono text-xs text-muted-foreground">{a.app_code}</span>
      <span className="font-medium">{a.company}</span>
      <span className="text-muted-foreground">· {a.role}</span>
      <StatusChip status={a.status} />
    </Link>
  );
}

/** Inline search for the application to attach an e-mail to (works the same on phone and laptop). */
function AppPicker({ onPick, onCancel, busy }: { onPick: (code: string) => void; onCancel: () => void; busy: boolean }) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Application[]>([]);
  const [doneQ, setDoneQ] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      api<ListResponse>("/applications", { query: { q, limit: 8, sort: "date_applied", order: "desc" }, signal: ctrl.signal })
        .then((r) => {
          setResults(r.items);
          setDoneQ(q);
        })
        .catch(() => {});
    }, 250);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [q]);
  return (
    <div className="grid gap-2 rounded-md border bg-muted/40 p-2">
      <div className="flex items-center gap-2">
        <Search className="size-4 text-muted-foreground" />
        <Input autoFocus aria-label="Find the application" placeholder="Company, role or APP code" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button variant="ghost" size="icon" className="size-11 md:size-8" aria-label="Cancel" onClick={onCancel}>
          <X />
        </Button>
      </div>
      <ul className="grid gap-1">
        {results.map((a) => (
          <li key={a.app_code}>
            <button
              type="button"
              disabled={busy}
              onClick={() => onPick(a.app_code)}
              className="flex min-h-11 w-full items-center gap-2 rounded-md px-2 text-left text-sm hover:bg-background disabled:opacity-50 md:min-h-9"
            >
              <span className="font-mono text-xs text-muted-foreground">{a.app_code}</span>
              <span className="font-medium">{a.company}</span>
              <span className="truncate text-muted-foreground">· {a.role}</span>
              <span className="ml-auto">
                <StatusChip status={a.display_status} />
              </span>
            </button>
          </li>
        ))}
        {doneQ !== q && <li className="px-2 py-1 text-sm text-muted-foreground">Searching…</li>}
        {doneQ === q && results.length === 0 && <li className="px-2 py-1 text-sm text-muted-foreground">No matches.</li>}
      </ul>
    </div>
  );
}

function Card({ item, onDone }: { item: ReviewItem; onDone: (id: number) => void }) {
  const { openWith } = useAddApplication();
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const e = item.email;
  const p = item.payload;
  const out = (e?.direction ?? p.direction) === "out";
  const suggested = p.suggested_app_code && item.applications.find((a) => a.app_code === p.suggested_app_code);

  async function resolve(action: "approve" | "reassign" | "dismiss", extra: Record<string, unknown> = {}) {
    setBusy(true);
    try {
      const r = await api<{ status: string; app_code: string | null; application: Application | null }>(`/review/${item.id}/resolve`, {
        method: "POST",
        body: { action, ...extra },
      });
      toast.success(action === "dismiss" ? "Dismissed" : `Done${r.app_code ? `: ${r.app_code}` : ""}`);
      notify();
      onDone(item.id);
      return r;
    } catch (err) {
      toast.error((err as Error).message);
      if (err instanceof ApiError && err.status === 409) onDone(item.id); // resolved elsewhere: drop it from the list
      throw err;
    } finally {
      setBusy(false);
    }
  }

  function createFromDraft() {
    const d = p.draft ?? {};
    openWith({
      title: "Create application from this e-mail",
      description: "Check the details. Saving creates the application and attaches the e-mail to it.",
      submitLabel: "Create application",
      prefill: {
        company: d.company ?? "",
        role: d.role ?? "",
        platform: d.platform ?? "Other",
        date_applied: d.date_applied ?? todayLocal(),
        last_update_date: d.date_applied ?? todayLocal(),
        contact: d.contact ?? "",
        job_ref: d.job_ref ?? "",
      },
      save: async (application) => {
        const r = await resolve("approve", { application });
        if (!r.application) throw new Error("The application was not created.");
        return r.application;
      },
    });
  }

  let approve: { label: string; run: () => void } | null = null;
  if (item.type === "new_application") approve = { label: "Create application", run: createFromDraft };
  else if (item.type === "blocked_status_change" && p.suggested_status)
    approve = { label: `Set to ${p.suggested_status}`, run: () => void resolve("approve").catch(() => {}) };
  else if (item.type === "conflict") approve = { label: "Re-apply the change", run: () => void resolve("approve").catch(() => {}) };
  else if (item.type === "unmatched_email" && suggested)
    approve = { label: `Attach to ${suggested.app_code}`, run: () => void resolve("approve").catch(() => {}) };

  return (
    <li id={`item-${item.id}`} className="surface grid min-w-0 scroll-mt-20 gap-3 p-4 text-[0.8125rem] transition-shadow data-[flash]:ring-2 data-[flash]:ring-primary/50">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {out ? <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem] font-medium">📤 You sent</span> : e?.classification && (
          <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem] font-medium">✉️ {e.classification}</span>
        )}
        {e?.summary_source && !out && <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem]">{SOURCE[e.summary_source]}</span>}
        <span className="tabular-nums">{formatDateTime(e?.received_at ?? item.created_at)}</span>
      </div>

      <div className="grid gap-1">
        <div className="text-sm font-medium [overflow-wrap:anywhere]">{tidy(e?.subject || p.subject) || "(no subject)"}</div>
        <div className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{out ? `To: ${(p.to ?? []).join(", ") || "—"}` : `From: ${e?.from_address ?? "—"}`}</div>
        {tidy(e?.summary || p.summary) && <p className="text-muted-foreground">{tidy(e?.summary || p.summary)}</p>}
        {p.action_needed && (
          <p>
            <span className="font-medium">Next: </span>
            {p.action_needed}
          </p>
        )}
      </div>

      {item.type === "blocked_status_change" && p.current_status && p.suggested_status && (
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusChip status={p.current_status} /> → <StatusChip status={p.suggested_status} />
        </div>
      )}
      {item.type === "conflict" && p.proposed_changes && (
        <ul className="list-disc pl-5 text-muted-foreground">
          {Object.entries(p.proposed_changes).map(([k, v]) => (
            <li key={k}>
              {k.replace(/_/g, " ")}: {Array.isArray(v) ? `${v.length} item(s)` : String(v)}
            </li>
          ))}
        </ul>
      )}
      {item.type === "new_application" && p.draft && (
        <p className="text-muted-foreground">
          Draft: <span className="font-medium text-foreground">{p.draft.company || "company?"}</span> · {p.draft.role || "role?"} ·{" "}
          {p.draft.platform || "—"} · applied {formatDate(p.draft.date_applied ?? null)}
        </p>
      )}
      {item.reason && <p className="text-xs text-muted-foreground">{item.reason}</p>}

      {item.applications.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {item.applications.map((a) => (
            <AppChip key={a.app_code} a={a} />
          ))}
        </div>
      )}

      {picking ? (
        <AppPicker busy={busy} onCancel={() => setPicking(false)} onPick={(code) => void resolve("reassign", { app_code: code }).catch(() => {})} />
      ) : (
        <div className="flex flex-wrap gap-2">
          {approve && (
            <Button className="h-11 md:h-8" disabled={busy} onClick={approve.run}>
              <Check /> {approve.label}
            </Button>
          )}
          {item.type !== "conflict" && (
            <Button variant="outline" className="h-11 md:h-8" disabled={busy} onClick={() => setPicking(true)}>
              {item.type === "new_application" ? "It's an existing application…" : approve ? "Attach elsewhere…" : "Attach to…"}
            </Button>
          )}
          <Button variant="ghost" className="h-11 md:h-8" disabled={busy} onClick={() => void resolve("dismiss").catch(() => {})}>
            Dismiss
          </Button>
        </div>
      )}
    </li>
  );
}

export function ReviewView() {
  const [data, setData] = useState<ReviewList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    api<ReviewList>("/review", { signal: ctrl.signal })
      .then((r) => {
        setData(r);
        setError(null);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [tick]);

  const loaded = data !== null;
  // Links from the notifications bell point at /review#item-<id>: bring that card into view once it has rendered.
  useEffect(() => {
    if (!loaded) return;
    function focusHash() {
      const id = window.location.hash.slice(1);
      const el = id ? document.getElementById(id) : null;
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.dataset.flash = "";
      setTimeout(() => delete el.dataset.flash, 1800);
    }
    const raf = requestAnimationFrame(focusHash);
    window.addEventListener("hashchange", focusHash);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("hashchange", focusHash);
    };
  }, [loaded]);

  const drop = (id: number) => setData((d) => (d ? { ...d, total: d.total - 1, items: d.items.filter((i) => i.id !== id) } : d));

  return (
    <div className="grid grid-cols-1 gap-4">
      <div className="grid gap-0.5">
        <h1 className="page-title">Needs review</h1>
        <p className="meta">
          {data ? `${data.items.length} item${data.items.length === 1 ? "" : "s"} waiting for you` : "Loading…"}. Nothing here changes until you decide.
        </p>
      </div>
      {error && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          <span>Could not load review items: {error}</span>
          <Button variant="outline" onClick={() => setTick((n) => n + 1)}>
            Retry
          </Button>
        </div>
      )}
      {!data && !error && (
        <div className="grid gap-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-40 w-full" />
          ))}
        </div>
      )}
      {data && data.items.length === 0 && (
        <div className="surface grid justify-items-center gap-1 px-6 py-12 text-center">
          <CircleCheckBig className="mb-1 size-6 text-emerald-600 dark:text-emerald-400" />
          <p className="section-title">All caught up</p>
          <p className="max-w-sm text-sm text-muted-foreground">
            When a sync finds an e-mail it cannot place, a new application, or a change it is not allowed to make, it waits here for you.
          </p>
        </div>
      )}
      {data &&
        SECTIONS.map((s) => {
          const items = data.items.filter((i) => i.type === s.type);
          if (!items.length) return null;
          return (
            <section key={s.type} className="grid gap-2" aria-labelledby={`sec-${s.type}`}>
              <div>
                <h2 id={`sec-${s.type}`} className="section-title">
                  {s.title} <span className="font-normal text-muted-foreground tabular-nums">{items.length}</span>
                </h2>
                <p className="meta">{s.help}</p>
              </div>
              <ul className="grid gap-2">
                {items.map((i) => (
                  <Card key={i.id} item={i} onDone={drop} />
                ))}
              </ul>
            </section>
          );
        })}
    </div>
  );
}
