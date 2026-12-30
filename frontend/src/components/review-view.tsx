"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { Check, ChevronRight, CircleCheckBig, Clock, ExternalLink, Search, X } from "lucide-react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED, useAddApplication } from "@/components/add-application";
import { ReviewEmailPanel } from "@/components/review-email";
import { StatusChip } from "@/components/status-chip";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { formatDate, formatDateTime, tidy, todayLocal } from "@/lib/format";
import type { AnswerResult, Application, BulkResult, ListResponse, ReviewApp, ReviewGroup, ReviewItem, ReviewList, UnsureKind } from "@/lib/types";
import { cn } from "@/lib/utils";

const GROUPS: { group: ReviewGroup; title: string; help: string }[] = [
  { group: "answer", title: "Needs an answer", help: "Somebody is waiting for you: a message, a test or an interview. Nearest deadline first." },
  { group: "unsure", title: "We could not read this for sure", help: "Say what each e-mail is. Nothing is guessed for you." },
  { group: "duplicate", title: "Possible duplicates", help: "These look like applications you already have." },
  { group: "unconfirmed", title: "Unconfirmed", help: "The sync could not confirm who sent these or which job they are about." },
  { group: "other", title: "Everything else", help: "New applications, unmatched e-mails and changes the sync may not make alone." },
];

const SOURCE: Record<string, string> = { ai: "✨ AI", rules: "⚡ Quick", pending: "⏳ Pending" };

const KINDS: { kind: UnsureKind; label: string }[] = [
  { kind: "received", label: "Received" },
  { kind: "rejection", label: "Rejection" },
  { kind: "interview", label: "Interview" },
  { kind: "test", label: "Test" },
  { kind: "reply", label: "Needs a reply" },
  { kind: "not_job", label: "Not about a job" },
];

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
      <span className="whitespace-nowrap font-mono text-xs text-muted-foreground">{a.app_code}</span>
      <span className="font-medium">{a.company}</span>
      <span className="text-muted-foreground">· {a.role}</span>
      <StatusChip status={a.status} />
    </Link>
  );
}

/** A 44px tap target around a native checkbox. */
function Tick({ checked, mixed, disabled, label, onChange, children }: { checked: boolean; mixed?: boolean; disabled?: boolean; label: string; onChange: (v: boolean) => void; children?: React.ReactNode }) {
  return (
    <label className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center gap-2 text-[0.8125rem]">
      <input
        type="checkbox"
        aria-label={label}
        className="size-5 accent-[var(--primary)] md:size-4"
        checked={checked}
        disabled={disabled}
        ref={(el) => {
          if (el) el.indeterminate = !!mixed;
        }}
        onChange={(e) => onChange(e.target.checked)}
      />
      {children}
    </label>
  );
}

/** When an answer is due, in words; the colour only repeats what the words say. */
function Deadline({ date }: { date: string }) {
  const days = Math.round((Date.parse(date) - Date.parse(todayLocal())) / 86_400_000);
  const when =
    days < -1 ? `passed ${-days} days ago` : days === -1 ? "passed yesterday" : days === 0 ? "due today" : days === 1 ? "due tomorrow" : `${days} days left`;
  return (
    <p
      className={cn(
        "inline-flex w-fit flex-wrap items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium",
        days < 0
          ? "bg-red-500/10 text-red-800 dark:text-red-200"
          : days <= 3
            ? "bg-amber-500/10 text-amber-900 dark:text-amber-200"
            : "bg-muted text-muted-foreground",
      )}
    >
      <Clock aria-hidden className="size-3.5" />
      Answer by {formatDate(date)} · {when}
    </p>
  );
}

/** The item's other e-mails, folded away: the card shows the newest. Dates and subjects come with the list. */
function MoreEmails({ mails }: { mails: NonNullable<ReviewItem["payload"]["related"]> }) {
  return (
    <details className="group">
      <summary className="inline-flex min-h-11 cursor-pointer list-none items-center gap-1 rounded-md pr-2 text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-7 [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" />
        {mails.length} more e-mail{mails.length === 1 ? "" : "s"}
      </summary>
      <ul className="grid gap-1 border-l pl-3 text-xs">
        {mails.map((m) => (
          <li key={m.id}>
            <span className="tabular-nums text-muted-foreground">{formatDateTime(m.date)}</span> · {tidy(m.subject) || "(no subject)"}
          </li>
        ))}
      </ul>
    </details>
  );
}

/** The six answers to mail nobody could read, with the mail itself one tap away. */
function UnsureActions({ item, busy, onAnswer }: { item: ReviewItem; busy: boolean; onAnswer: (kind: UnsureKind) => void }) {
  const [reading, setReading] = useState(false);
  return (
    <>
      <Button variant="ghost" className="h-11 w-fit md:h-8" aria-expanded={reading} onClick={() => setReading((r) => !r)}>
        {reading ? "Close the e-mail" : "Read the e-mail"}
      </Button>
      {reading && <ReviewEmailPanel item={item} foldable={false} />}
      <div role="group" aria-label="What is this e-mail?" className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
        {KINDS.map(({ kind, label }) => (
          <Button key={kind} variant="outline" className="h-11 md:h-8" disabled={busy} onClick={() => onAnswer(kind)}>
            {label}
          </Button>
        ))}
      </div>
    </>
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
    <div className="grid grid-cols-1 gap-2 rounded-md border bg-muted/40 p-2">
      <div className="flex items-center gap-2">
        <Search className="size-4 text-muted-foreground" />
        <Input autoFocus autoComplete="off" aria-label="Find the application" placeholder="Company, role or APP code" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button variant="ghost" size="icon" className="size-11 md:size-8" aria-label="Cancel" onClick={onCancel}>
          <X />
        </Button>
      </div>
      <ul className="grid grid-cols-1 gap-1">
        {results.map((a) => (
          <li key={a.app_code}>
            <button
              type="button"
              disabled={busy}
              onClick={() => onPick(a.app_code)}
              className="flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-md px-2 py-1 text-left text-sm hover:bg-background disabled:opacity-50 md:min-h-9"
            >
              <span className="whitespace-nowrap font-mono text-xs text-muted-foreground">{a.app_code}</span>
              <span className="font-medium">{a.company}</span>
              <span className="min-w-0 text-muted-foreground [overflow-wrap:anywhere]">· {a.role}</span>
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

function Card({
  item,
  selected,
  locked,
  error,
  onSelect,
  onDone,
  onReplace,
}: {
  item: ReviewItem;
  selected: boolean;
  /** a bulk action is running */
  locked: boolean;
  /** why the last bulk action left this item open */
  error?: string;
  onSelect: (id: number, on: boolean) => void;
  onDone: (id: number) => void;
  /** an answer made an ordinary question of it */
  onReplace: (id: number, next: ReviewItem) => void;
}) {
  const { openWith } = useAddApplication();
  const [working, setBusy] = useState(false);
  const busy = working || locked;
  const [picking, setPicking] = useState(false);
  const e = item.email;
  const p = item.payload;
  const out = (e?.direction ?? p.direction) === "out";
  const unsure = item.type === "unsure_email";
  const suggested = p.suggested_app_code && item.applications.find((a) => a.app_code === p.suggested_app_code);
  // mail already on an application that waits for your answer: it is marked done, never turned into a new one
  const answered = item.type === "unmatched_email" && item.app_code;
  const subject = tidy(e?.subject || p.subject) || "(no subject)";
  // a draft that may be an application already listed can be attached to it in one tap
  const similar = item.type === "new_application" ? p.similar_app_code : undefined;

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

  async function answer(kind: UnsureKind) {
    setBusy(true);
    try {
      const r = await api<AnswerResult>(`/review/${item.id}/answer`, { method: "POST", body: { kind } });
      const app = r.application;
      if (app) toast.success(`${app.app_code} ${app.company}: ${app.status}`, { description: "Updated with this e-mail." });
      else if (!r.item) toast.success("Done. Nothing was changed.");
      notify();
      if (r.item) onReplace(item.id, r.item);
      else {
        // the card goes: whoever uses the keyboard goes on from its neighbour, not from the top of the page
        const card = document.getElementById(`item-${item.id}`);
        const near = card?.nextElementSibling ?? card?.previousElementSibling;
        onDone(item.id);
        requestAnimationFrame(() => (near as HTMLElement | null)?.focus({ preventScroll: true }));
      }
    } catch (err) {
      toast.error((err as Error).message);
      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) onDone(item.id); // answered elsewhere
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
      aside: <ReviewEmailPanel key={item.id} item={item} />,
      prefill: {
        company: d.company ?? "",
        role: d.role ?? "",
        location: d.location ?? "",
        status: d.status ?? "Waiting for Reply",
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
  if (item.type === "new_application") approve = { label: item.can_create ? "Create application" : "Complete and create…", run: createFromDraft };
  else if (answered) approve = { label: "Mark done", run: () => void resolve("approve").catch(() => {}) };
  else if (item.type === "blocked_status_change" && p.suggested_status)
    approve = { label: `Set to ${p.suggested_status}`, run: () => void resolve("approve").catch(() => {}) };
  else if (item.type === "conflict") approve = { label: "Re-apply the change", run: () => void resolve("approve").catch(() => {}) };
  else if (item.type === "unmatched_email" && suggested)
    approve = { label: `Attach to ${suggested.app_code}`, run: () => void resolve("approve").catch(() => {}) };

  return (
    <li id={`item-${item.id}`} tabIndex={-1} className="surface grid min-w-0 scroll-mt-20 grid-cols-1 gap-3 p-4 text-[0.8125rem] [overflow-wrap:anywhere] transition-shadow data-[flash]:ring-2 data-[flash]:ring-primary/50">
      <div className="-my-2 -ml-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Tick label={`Select: ${subject}`} checked={selected} disabled={locked} onChange={(on) => onSelect(item.id, on)} />
        {out ? <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem] font-medium">📤 You sent</span> : !unsure && e?.classification && (
          <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem] font-medium">✉️ {e.classification}</span>
        )}
        {e?.summary_source && !out && !unsure && <span className="rounded bg-muted px-1.5 py-px text-[0.6875rem]">{SOURCE[e.summary_source]}</span>}
        <span className="tabular-nums">{formatDateTime(e?.received_at ?? item.created_at)}</span>
      </div>

      {item.deadline && <Deadline date={item.deadline} />}

      <div className="grid gap-1">
        <div className="text-sm font-medium [overflow-wrap:anywhere]">{subject}</div>
        <div className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{out ? `To: ${(p.to ?? []).join(", ") || "—"}` : `From: ${e?.from_address ?? "—"}`}</div>
        {tidy(e?.summary || p.summary) && <p className="text-muted-foreground">{tidy(e?.summary || p.summary)}</p>}
        {p.action_needed && (
          <p>
            <span className="font-medium">Next: </span>
            {p.action_needed}
          </p>
        )}
      </div>

      {!!p.related?.length && <MoreEmails mails={p.related} />}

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
      {item.reason && !unsure && <p className="text-xs text-muted-foreground">{item.reason}</p>}

      {item.applications.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {item.applications.map((a) => (
            <AppChip key={a.app_code} a={a} />
          ))}
        </div>
      )}

      {error && (
        <p role="alert" className="rounded-md bg-red-500/10 px-2 py-1.5 text-xs text-red-800 dark:text-red-200">
          {error}
        </p>
      )}

      {unsure ? (
        <UnsureActions item={item} busy={busy} onAnswer={(kind) => void answer(kind)} />
      ) : picking ? (
        <AppPicker busy={busy} onCancel={() => setPicking(false)} onPick={(code) => void resolve("reassign", { app_code: code }).catch(() => {})} />
      ) : (
        <div className="flex flex-wrap gap-2">
          {approve && (
            <Button className="h-11 md:h-8" disabled={busy} onClick={approve.run}>
              <Check /> {approve.label}
            </Button>
          )}
          {similar && (
            <Button variant="outline" className="h-11 md:h-8" disabled={busy} onClick={() => void resolve("reassign", { app_code: similar }).catch(() => {})}>
              Attach to {similar}
            </Button>
          )}
          {answered && (
            <Link href={`/applications/${item.app_code}`} className={cn(buttonVariants({ variant: "outline" }), "h-11 md:h-8")}>
              <ExternalLink aria-hidden /> Open {item.app_code}
            </Link>
          )}
          {item.type !== "conflict" && (
            <Button variant={answered || similar ? "ghost" : "outline"} className="h-11 md:h-8" disabled={busy} onClick={() => setPicking(true)}>
              {similar ? "Attach elsewhere…" : item.type === "new_application" ? "It's an existing application…" : approve ? "Attach elsewhere…" : "Attach to…"}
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

function Group({
  title,
  help,
  items,
  selected,
  errors,
  busy,
  onSelect,
  onBulk,
  onDone,
  onReplace,
}: {
  title: string;
  help: string;
  items: ReviewItem[];
  selected: ReadonlySet<number>;
  errors: Record<number, string>;
  busy: boolean;
  onSelect: (ids: number[], on: boolean) => void;
  onBulk: (action: "create" | "dismiss", ids: number[]) => void;
  onDone: (id: number) => void;
  onReplace: (id: number, next: ReviewItem) => void;
}) {
  const id = useId();
  const picked = items.filter((i) => selected.has(i.id));
  const creatable = picked.filter((i) => i.can_create);
  const skipped = picked.length - creatable.length;
  const offersCreate = items.some((i) => i.can_create);
  return (
    <section className="grid grid-cols-1 gap-2" aria-labelledby={id}>
      <div>
        <h2 id={id} className="section-title">
          {title} <span className="font-normal text-muted-foreground tabular-nums">{items.length}</span>
        </h2>
        <p className="meta">{help}</p>
      </div>
      <div role="group" aria-label={`Actions for ${title}`} className="flex flex-wrap items-center gap-x-3 gap-y-2 pl-1">
        <Tick
          label={`Select all in ${title}`}
          checked={picked.length === items.length}
          mixed={picked.length > 0 && picked.length < items.length}
          disabled={busy}
          onChange={(on) => onSelect(items.map((i) => i.id), on)}
        >
          <span aria-hidden>Select all</span>
        </Tick>
        {picked.length > 0 && (
          <span role="status" className="meta tabular-nums">
            {picked.length} selected
          </span>
        )}
        <span className="flex flex-wrap gap-2">
          {offersCreate && (
            <Button className="h-11 md:h-8" disabled={busy || creatable.length === 0} onClick={() => onBulk("create", creatable.map((i) => i.id))}>
              <Check /> Create{creatable.length ? ` ${creatable.length}` : ""}
            </Button>
          )}
          <Button variant="outline" className="h-11 md:h-8" disabled={busy || picked.length === 0} onClick={() => onBulk("dismiss", picked.map((i) => i.id))}>
            <X /> Dismiss{picked.length ? ` ${picked.length}` : ""}
          </Button>
        </span>
        {offersCreate && skipped > 0 && (
          <span className="meta">
            Create leaves out {skipped} selected item{skipped === 1 ? "" : "s"} without a complete draft.
          </span>
        )}
      </div>
      <ul className="grid grid-cols-1 gap-2">
        {items.map((i) => (
          <Card
            key={i.id}
            item={i}
            selected={selected.has(i.id)}
            locked={busy}
            error={errors[i.id]}
            onSelect={(itemId, on) => onSelect([itemId], on)}
            onDone={onDone}
            onReplace={onReplace}
          />
        ))}
      </ul>
    </section>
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

  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [dismissing, setDismissing] = useState<number[] | null>(null);

  const select = (ids: number[], on: boolean) =>
    setSelected((s) => {
      const next = new Set(s);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });

  /** Items that could not be done stay, stay selected and say why. */
  async function bulk(action: "create" | "dismiss", ids: number[]) {
    setBusy(true);
    try {
      const r = await api<BulkResult>("/review/bulk", { method: "POST", body: { ids, action } });
      const ok = r.results.filter((x) => x.ok).map((x) => x.id);
      select(ok, false);
      setErrors(Object.fromEntries(r.results.filter((x) => !x.ok).map((x) => [x.id, x.error ?? "Could not be done."])));
      setData((d) => (d ? { ...d, items: d.items.filter((i) => !ok.includes(i.id)) } : d));
      // "create" attaches a draft that is plainly an application already listed, instead of adding it twice
      const attached = r.results.filter((x) => x.ok && x.status === "reassigned");
      const done = [
        action === "dismiss" ? `${r.done} dismissed` : `${r.done - attached.length} created`,
        ...(attached.length ? [`${attached.length} attached to ${attached.map((x) => x.app_code).join(", ")} (already listed)`] : []),
        ...(r.failed ? [`${r.failed} still open. See the note on each.`] : []),
      ].join(", ");
      if (r.failed) toast.error(done);
      else toast.success(done);
      notify();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      setTick((n) => n + 1); // one decision can close other items too
    }
  }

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

  /**
   * The new question stands where the old one was asked from, in the same group until the list is loaded again: moved to
   * its own group it would leave the screen. Focus follows it, as its buttons replace the old ones.
   */
  const replace = (id: number, next: ReviewItem) => {
    select([id], false);
    setData((d) => (d ? { ...d, items: d.items.map((i) => (i.id === id ? { ...next, group: i.group } : i)) } : d));
    requestAnimationFrame(() => document.getElementById(`item-${next.id}`)?.focus({ preventScroll: true }));
  };

  return (
    <div className="grid grid-cols-1 gap-4">
      <div className="grid gap-0.5">
        <h1 className="page-title">Needs review</h1>
        <p className="meta">
          {data ? `${data.total} item${data.total === 1 ? "" : "s"} waiting for you${data.total > data.items.length ? `, the newest ${data.items.length} are here` : ""}` : "Loading…"}. Nothing here changes until you decide.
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
        GROUPS.map((g) => {
          const items = data.items.filter((i) => i.group === g.group);
          if (!items.length) return null;
          // nearest (or longest passed) deadline first; the rest keep the server's newest-first order
          if (g.group === "answer") items.sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999"));
          return (
            <Group
              key={g.group}
              title={g.title}
              help={g.help}
              items={items}
              selected={selected}
              errors={errors}
              busy={busy}
              onSelect={select}
              onBulk={(action, ids) => (action === "dismiss" ? setDismissing(ids) : void bulk(action, ids))}
              onDone={drop}
              onReplace={replace}
            />
          );
        })}
      <Dialog open={dismissing !== null} onOpenChange={(o) => !o && setDismissing(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              Dismiss {dismissing?.length} item{dismissing?.length === 1 ? "" : "s"}?
            </DialogTitle>
            <DialogDescription>They leave this list and do not come back. No application is changed.</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button variant="outline" onClick={() => setDismissing(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => {
                if (dismissing) void bulk("dismiss", dismissing);
                setDismissing(null);
              }}
            >
              Dismiss
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
