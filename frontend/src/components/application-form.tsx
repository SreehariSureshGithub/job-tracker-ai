"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { TriangleAlert } from "lucide-react";

import { JobPasteBox } from "@/components/job-paste-box";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { todayLocal } from "@/lib/format";
import { PLATFORMS, STATUSES, type Application, type DuplicateMatch } from "@/lib/types";

export type FormValues = {
  company: string;
  role: string;
  date_applied: string;
  location: string;
  platform: string;
  job_ref: string;
  contact: string;
  status: string;
  last_update_date: string;
  latest_reply_summary: string;
  notes: string;
  follow_up_count: string;
  last_follow_up_date: string;
  status_locked: boolean;
};

const NULLABLE_TEXT = ["location", "job_ref", "contact", "latest_reply_summary", "notes"] as const;

export function valuesFrom(a?: Application | null): FormValues {
  const today = todayLocal();
  return {
    company: a?.company ?? "",
    role: a?.role ?? "",
    date_applied: a?.date_applied ?? today,
    location: a?.location ?? "",
    platform: a?.platform ?? "Other",
    job_ref: a?.job_ref ?? "",
    contact: a?.contact ?? "",
    status: a?.status ?? "Waiting for Reply",
    last_update_date: a?.last_update_date ?? today,
    latest_reply_summary: a?.latest_reply_summary ?? "",
    notes: a?.notes ?? "",
    follow_up_count: String(a?.follow_up_count ?? 0),
    last_follow_up_date: a?.last_follow_up_date ?? "",
    status_locked: a?.status_locked ?? false,
  };
}

/** Payload for POST: everything that has a value. */
export function createPayload(v: FormValues) {
  const p: Record<string, unknown> = {
    company: v.company.trim(),
    role: v.role.trim(),
    platform: v.platform,
    status: v.status,
    date_applied: v.date_applied || undefined,
    last_update_date: v.last_update_date || undefined,
    follow_up_count: Number(v.follow_up_count) || 0,
    last_follow_up_date: v.last_follow_up_date || undefined,
    status_locked: v.status_locked,
  };
  for (const f of NULLABLE_TEXT) if (v[f].trim()) p[f] = v[f].trim();
  return p;
}

/** Payload for PATCH: only the fields that differ from the loaded application. */
export function changedPayload(v: FormValues, initial: Application) {
  const base = valuesFrom(initial);
  const p: Record<string, unknown> = {};
  for (const key of Object.keys(v) as (keyof FormValues)[]) {
    if (v[key] === base[key]) continue;
    if (key === "follow_up_count") p[key] = Number(v[key]) || 0;
    else if (key === "status_locked") p[key] = v[key];
    else if (key === "last_follow_up_date") p[key] = v[key] || null;
    else if ((NULLABLE_TEXT as readonly string[]).includes(key)) p[key] = (v[key] as string).trim() || null;
    else p[key] = typeof v[key] === "string" ? (v[key] as string).trim() : v[key];
  }
  return p;
}

function Field({
  label,
  htmlFor,
  required,
  className,
  children,
}: {
  label: string;
  htmlFor: string;
  required?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={`grid gap-1.5 ${className ?? ""}`}>
      <Label htmlFor={htmlFor}>
        {label}
        {required && <span aria-hidden className="text-destructive"> *</span>}
      </Label>
      {children}
    </div>
  );
}

export function ApplicationForm({
  mode,
  initial,
  submitting,
  submitLabel,
  onSubmit,
  onCancel,
  prefill,
}: {
  mode: "create" | "edit";
  initial?: Application;
  /** create mode: starting values (e.g. a review draft) */
  prefill?: Partial<FormValues>;
  submitting: boolean;
  submitLabel: string;
  onSubmit: (values: FormValues) => void;
  onCancel?: () => void;
}) {
  const [v, setV] = useState<FormValues>(() => ({ ...valuesFrom(initial), ...prefill }));
  const [dups, setDups] = useState<DuplicateMatch[]>([]);

  // The parent remounts this form (via `key`) when the loaded application changes.

  const set = <K extends keyof FormValues>(k: K, val: FormValues[K]) => setV((s) => ({ ...s, [k]: val }));

  // Non-blocking duplicate warning (create only).
  const dupCheckActive = mode === "create" && v.company.trim().length >= 2 && v.role.trim().length >= 2;
  useEffect(() => {
    if (!dupCheckActive) return;
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      api<{ matches: DuplicateMatch[] }>("/applications/check-duplicates", {
        query: { company: v.company.trim(), role: v.role.trim() },
        signal: ctrl.signal,
      })
        .then((r) => setDups(r.matches))
        .catch(() => {});
    }, 400);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [dupCheckActive, v.company, v.role]);
  const shownDups = dupCheckActive ? dups : [];

  const dirty = useMemo(
    () => (mode === "edit" && initial ? Object.keys(changedPayload(v, initial)).length > 0 : true),
    [mode, initial, v],
  );
  const valid = v.company.trim() !== "" && v.role.trim() !== "" && v.date_applied !== "" && v.last_update_date !== "";
  const id = (n: string) => `${mode}-${n}`;

  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (valid && dirty) onSubmit(v);
      }}
    >
      {mode === "create" && <JobPasteBox onFill={(patch) => setV((s) => ({ ...s, ...patch }))} />}

      {shownDups.length > 0 && (
        <div
          role="status"
          className="flex gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200"
        >
          <TriangleAlert className="mt-0.5 size-4 shrink-0" />
          <div>
            Possible duplicate — you can still save:
            <ul className="mt-1 list-disc pl-4">
              {shownDups.map((d) => (
                <li key={d.app_code}>
                  <Link href={`/applications/${d.app_code}`} target="_blank" className="font-medium underline">
                    {d.app_code}
                  </Link>{" "}
                  {d.company} — {d.role} ({d.status})
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Company" htmlFor={id("company")} required>
          <Input autoComplete="off" id={id("company")} value={v.company} onChange={(e) => set("company", e.target.value)} required />
        </Field>
        <Field label="Role" htmlFor={id("role")} required>
          <Input autoComplete="off" id={id("role")} value={v.role} onChange={(e) => set("role", e.target.value)} required />
        </Field>
        <Field label="Location" htmlFor={id("location")}>
          <Input autoComplete="off" id={id("location")} value={v.location} onChange={(e) => set("location", e.target.value)} />
        </Field>
        <Field label="Platform" htmlFor={id("platform")}>
          <Select value={v.platform} onValueChange={(x) => set("platform", x ?? "Other")}>
            <SelectTrigger id={id("platform")} className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {PLATFORMS.map((p) => (
                <SelectItem key={p} value={p}>
                  {p}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field label="Status" htmlFor={id("status")}>
          <Select value={v.status} onValueChange={(x) => set("status", x ?? "Waiting for Reply")}>
            <SelectTrigger id={id("status")} className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATUSES.map((s) => (
                <SelectItem key={s} value={s}>
                  {s}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field label="Date applied" htmlFor={id("date_applied")} required>
          <Input autoComplete="off" id={id("date_applied")} type="date" value={v.date_applied} onChange={(e) => set("date_applied", e.target.value)} required />
        </Field>
        <Field label="Job URL / ID" htmlFor={id("job_ref")}>
          <Input autoComplete="off" id={id("job_ref")} value={v.job_ref} onChange={(e) => set("job_ref", e.target.value)} />
        </Field>
        <Field label="Contact" htmlFor={id("contact")}>
          <Input autoComplete="off" id={id("contact")} value={v.contact} onChange={(e) => set("contact", e.target.value)} />
        </Field>
        <Field label="Last update" htmlFor={id("last_update_date")} required>
          <Input autoComplete="off" id={id("last_update_date")} type="date" value={v.last_update_date} onChange={(e) => set("last_update_date", e.target.value)} required />
        </Field>
        <Field label="Follow-ups sent" htmlFor={id("follow_up_count")}>
          <Input autoComplete="off" id={id("follow_up_count")} type="number" min={0} inputMode="numeric" value={v.follow_up_count} onChange={(e) => set("follow_up_count", e.target.value)} />
        </Field>
        <Field label="Last follow-up" htmlFor={id("last_follow_up_date")}>
          <Input autoComplete="off" id={id("last_follow_up_date")} type="date" value={v.last_follow_up_date} onChange={(e) => set("last_follow_up_date", e.target.value)} />
        </Field>
        <Field label="Status locked" htmlFor={id("status_locked")}>
          <label className="flex min-h-11 w-full cursor-pointer items-center gap-2.5 text-sm md:min-h-8">
            <input
              id={id("status_locked")}
              type="checkbox"
              className="size-5 accent-[var(--primary)] md:size-4"
              checked={v.status_locked}
              onChange={(e) => set("status_locked", e.target.checked)}
            />
            Automation may not change the status
          </label>
        </Field>
      </div>

      <Field label="Latest reply summary" htmlFor={id("latest_reply_summary")}>
        <Textarea autoComplete="off" id={id("latest_reply_summary")} rows={2} value={v.latest_reply_summary} onChange={(e) => set("latest_reply_summary", e.target.value)} />
      </Field>
      <Field label="Notes" htmlFor={id("notes")}>
        <Textarea autoComplete="off" id={id("notes")} rows={3} value={v.notes} onChange={(e) => set("notes", e.target.value)} />
      </Field>

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        {onCancel && (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" disabled={submitting || !valid || !dirty}>
          {submitting ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}
