"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Lock, MoreHorizontal } from "lucide-react";
import { toast } from "sonner";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { NotDelivered, StatusChip } from "@/components/status-chip";
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { STATUSES, type Application, type ListResponse, type Status } from "@/lib/types";
import { cn } from "@/lib/utils";

export type BoardFilters = { q: string; statuses: string[]; platforms: string[]; from: string; to: string; due?: string };

const MAX = 500;

/** Kanban: one column per status. Drag a card (laptop) or use its "Move to" menu (any device). Saved as you (user). */
export function KanbanBoard({ filters }: { filters: BoardFilters }) {
  const [apps, setApps] = useState<Application[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [dragOver, setDragOver] = useState<Status | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const key = JSON.stringify(filters);

  useEffect(() => {
    const on = () => setTick((n) => n + 1);
    window.addEventListener(APPLICATIONS_CHANGED, on);
    return () => window.removeEventListener(APPLICATIONS_CHANGED, on);
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    const f = JSON.parse(key) as BoardFilters;
    api<ListResponse>("/applications", {
      query: { q: f.q, status: f.statuses, platform: f.platforms, date_from: f.from, date_to: f.to, due: f.due || undefined, sort: "last_update_date", order: "desc", limit: MAX },
      signal: ctrl.signal,
    })
      .then((r) => {
        setApps(r.items);
        setError(null);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [key, tick]);

  async function patchStatus(a: Application, status: Status): Promise<Application | null> {
    setSaving(a.app_code);
    try {
      const row = await api<Application>(`/applications/${a.app_code}`, {
        method: "PATCH",
        body: { status, expected_updated_at: a.updated_at },
      });
      setApps((list) => (list ? list.map((x) => (x.app_code === row.app_code ? row : x)) : list));
      return row;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        toast.error(`${a.app_code} was changed elsewhere. The board has been reloaded.`);
        setTick((n) => n + 1);
      } else toast.error((e as Error).message);
      return null;
    } finally {
      setSaving(null);
    }
  }

  async function move(a: Application, status: Status) {
    if (status === a.status) return;
    const before = a.status;
    const row = await patchStatus(a, status);
    if (!row) return;
    toast.success(`${a.app_code} moved to ${status}`, {
      action: { label: "Undo", onClick: () => void patchStatus(row, before) },
    });
  }

  if (error)
    return (
      <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
        Could not load the board: {error}
      </div>
    );
  if (!apps)
    return (
      <div className="flex gap-3 overflow-hidden">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-96 w-[85vw] shrink-0 md:w-72" />
        ))}
      </div>
    );

  const byStatus = new Map<Status, Application[]>(STATUSES.map((s) => [s, []]));
  for (const a of apps) byStatus.get(a.display_status)?.push(a);
  const shown = filters.statuses.length ? STATUSES.filter((s) => filters.statuses.includes(s)) : STATUSES;

  return (
    <div className="grid grid-cols-1 gap-2">
      {apps.length >= MAX && <p className="text-sm text-amber-700 dark:text-amber-300">Showing the {MAX} most recently updated. Filter to narrow it down.</p>}
      <div className="-mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-2 md:mx-0 md:px-0" aria-label="Applications by status">
        {shown.map((status) => {
          const cards = byStatus.get(status) ?? [];
          return (
            <section
              key={status}
              aria-label={`${status}, ${cards.length}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(status);
              }}
              onDragLeave={() => setDragOver((s) => (s === status ? null : s))}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(null);
                const a = apps.find((x) => x.app_code === e.dataTransfer.getData("text/plain"));
                if (a) void move(a, status);
              }}
              className={cn(
                "flex max-h-[72vh] w-[85vw] shrink-0 snap-start flex-col rounded-lg border bg-muted/40 transition-shadow md:w-64",
                dragOver === status && "ring-2 ring-primary",
              )}
            >
              <header className="flex items-center justify-between gap-2 px-3 py-2.5">
                <StatusChip status={status} />
                <span className="text-xs font-medium tabular-nums text-muted-foreground">{cards.length}</span>
              </header>
              <ul className="grid gap-1.5 overflow-y-auto px-2 pb-2">
                {cards.map((a) => (
                  <li
                    key={a.app_code}
                    draggable
                    onDragStart={(e) => e.dataTransfer.setData("text/plain", a.app_code)}
                    className={cn("surface grid cursor-grab gap-1 p-2.5 text-[0.8125rem] transition-shadow hover:shadow-md active:cursor-grabbing", saving === a.app_code && "opacity-50")}
                  >
                    <div className="flex items-start gap-1">
                      <Link href={`/applications/${a.app_code}`} className="inline-flex min-h-11 min-w-0 flex-1 items-center font-medium hover:underline md:min-h-0">
                        <span className="min-w-0 [overflow-wrap:anywhere]">{a.company}</span>
                        {a.status_locked && <Lock className="ml-1.5 inline size-3 shrink-0 text-muted-foreground" aria-label="Status locked" />}
                      </Link>
                      {/* laptop: drag the card, or use this small menu */}
                      <DropdownMenu>
                        <DropdownMenuTrigger
                          aria-label={`Move ${a.app_code}`}
                          disabled={saving === a.app_code}
                          className="-mr-1 -mt-0.5 hidden size-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground data-[popup-open]:bg-accent md:inline-flex"
                        >
                          <MoreHorizontal className="size-4" />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-48">
                          <DropdownMenuGroup>
                            <DropdownMenuLabel>Move to</DropdownMenuLabel>
                            {STATUSES.filter((st) => st !== a.status).map((st) => (
                              <DropdownMenuItem key={st} onClick={() => void move(a, st)}>
                                {st}
                              </DropdownMenuItem>
                            ))}
                          </DropdownMenuGroup>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                    <div className="line-clamp-2 text-muted-foreground">{a.role}</div>
                    <div className="text-[0.6875rem] text-muted-foreground">
                      {a.app_code} · {a.platform} · {formatDate(a.last_update_date)}
                    </div>
                    {a.undelivered && <NotDelivered className="w-fit" />}
                    {a.is_ghosted && a.status !== "Ghosted" && (
                      <div className="text-xs text-amber-700 dark:text-amber-300">No reply for a while (status is still Waiting for Reply)</div>
                    )}
                    <label className="mt-0.5 flex items-center gap-2 text-[0.6875rem] text-muted-foreground md:hidden">
                      Move to
                      <select
                        aria-label={`Move ${a.app_code} to`}
                        className="h-11 min-w-0 flex-1 rounded-md border bg-background px-1.5 text-xs text-foreground md:h-7"
                        value={a.status}
                        disabled={saving === a.app_code}
                        onChange={(e) => void move(a, e.target.value as Status)}
                      >
                        {STATUSES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </label>
                  </li>
                ))}
                {cards.length === 0 && <li className="rounded-md border border-dashed p-4 text-center text-xs text-muted-foreground">Drop a card here</li>}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}
