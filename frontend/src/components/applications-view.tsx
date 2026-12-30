"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { forwardRef, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Columns3, Lock, MailWarning, Plus, Rows3, Search, SearchX, X } from "lucide-react";

import { useAddApplication, APPLICATIONS_CHANGED } from "@/components/add-application";
import { KanbanBoard } from "@/components/kanban-board";
import { MultiFilter } from "@/components/multi-filter";
import { NotDelivered, StatusChip } from "@/components/status-chip";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { PLATFORMS, STATUSES, type ListResponse } from "@/lib/types";

const PAGE_SIZE = 25;

const COLUMNS = [
  { key: "app_code", label: "Code", cls: "w-24" },
  { key: "company", label: "Company", cls: "" },
  { key: "role", label: "Role", cls: "" },
  { key: "platform", label: "Platform", cls: "hidden w-32 @4xl:table-cell" },
  { key: "status", label: "Status", cls: "w-44" },
  { key: "date_applied", label: "Applied", cls: "w-32" },
  { key: "last_update_date", label: "Updated", cls: "hidden w-32 @4xl:table-cell" },
] as const;

const SORT_OPTIONS = [
  { value: "date_applied:desc", label: "Newest applied" },
  { value: "date_applied:asc", label: "Oldest applied" },
  { value: "last_update_date:desc", label: "Recently updated" },
  { value: "company:asc", label: "Company A–Z" },
  { value: "status:asc", label: "Status (pipeline order)" },
  { value: "app_code:desc", label: "Code (newest)" },
];

/**
 * What is in the search box. Kept here and not in the address, which the browser's history would keep for whoever uses
 * it next. It outlasts a visit to a detail page; the full page load at a change of person ends it.
 */
let savedSearch = "";

/**
 * Debounced search input. It only adopts a new `q` if this box did not push it (e.g. Clear), so typing is never
 * overwritten by its own delayed update.
 */
const SearchBox = forwardRef<HTMLInputElement, { q: string; onSearch: (v: string) => void }>(function SearchBox(
  { q, onSearch },
  ref,
) {
  const [text, setText] = useState(q);
  const [pushed, setPushed] = useState(q);
  const [lastQ, setLastQ] = useState(q);
  if (q !== lastQ) {
    setLastQ(q);
    if (q !== pushed) {
      setText(q);
      setPushed(q);
    }
  }
  useEffect(() => {
    if (text === pushed) return;
    const t = setTimeout(() => {
      setPushed(text);
      onSearch(text);
    }, 250);
    return () => clearTimeout(t);
  }, [text, pushed, onSearch]);
  return (
    <div className="relative md:w-72">
      <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input
        ref={ref}
        data-search-input
        autoComplete="off"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Search company, role, contact…  ( / )"
        aria-label="Search applications"
        className="pl-8"
      />
    </div>
  );
});

export function ApplicationsView() {
  const router = useRouter();
  const pathname = usePathname();
  const sp = useSearchParams();
  const { open: openAdd } = useAddApplication();

  const [q, setQ] = useState(() => savedSearch);
  const setSearch = useCallback((v: string) => {
    savedSearch = v;
    setQ(v);
  }, []);
  const statuses = sp.getAll("status");
  const platforms = sp.getAll("platform");
  const from = sp.get("from") ?? "";
  const to = sp.get("to") ?? "";
  const sort = sp.get("sort") ?? "date_applied";
  const order = sp.get("order") ?? "desc";
  const page = Math.max(1, Number(sp.get("page") ?? 1) || 1);
  const board = sp.get("view") === "board";
  const due = sp.get("due") === "followup" ? "followup" : "";

  const setParams = useCallback(
    (patch: Record<string, string | string[] | null>, keepPage = false) => {
      const next = new URLSearchParams(sp.toString());
      for (const [k, v] of Object.entries(patch)) {
        next.delete(k);
        if (Array.isArray(v)) v.forEach((x) => next.append(k, x));
        else if (v) next.set(k, v);
      }
      if (!keepPage) next.delete("page");
      next.delete("focus");
      next.delete("q"); // an address from before the search moved out of it
      const s = next.toString();
      router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false });
    },
    [sp, router, pathname],
  );

  const searchRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (sp.get("focus") === "search") {
      searchRef.current?.focus();
      setParams({}, true);
    }
  }, [sp, setParams]);

  // --- data ---
  const [data, setData] = useState<ListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [doneKey, setDoneKey] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  useEffect(() => {
    const on = () => setReloadTick((n) => n + 1);
    window.addEventListener(APPLICATIONS_CHANGED, on);
    return () => window.removeEventListener(APPLICATIONS_CHANGED, on);
  }, []);

  const key = sp.toString();
  const reqKey = `${key}|${q}|${reloadTick}`;
  const loading = doneKey !== reqKey;
  useEffect(() => {
    const ctrl = new AbortController();
    api<ListResponse>("/applications", {
      query: {
        q,
        status: statuses,
        platform: platforms,
        date_from: from,
        date_to: to,
        due: due || undefined,
        sort,
        order,
        limit: PAGE_SIZE,
        offset: (page - 1) * PAGE_SIZE,
      },
      signal: ctrl.signal,
    })
      .then((r) => {
        setData(r);
        setError(null);
        setDoneKey(reqKey);
      })
      .catch((e: Error) => {
        if (e.name === "AbortError") return;
        setError(e.message);
        setDoneKey(reqKey);
      });
    return () => ctrl.abort();
    // `key` captures every URL param; statuses/platforms are derived from it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reqKey]);

  function clearFilters() {
    setSearch("");
    router.replace(pathname, { scroll: false });
  }

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasFilters = !!(q || statuses.length || platforms.length || from || to || due);
  const sortValue = useMemo(() => `${sort}:${order}`, [sort, order]);

  function toggleSort(col: string) {
    if (sort === col) setParams({ sort: col, order: order === "asc" ? "desc" : "asc" });
    else setParams({ sort: col, order: col === "date_applied" || col === "last_update_date" ? "desc" : "asc" });
  }

  return (
    <div className="grid grid-cols-1 gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-baseline gap-2">
          <h1 className="page-title">Applications</h1>
          <span className="meta tabular-nums">{data ? `${total} ${hasFilters ? "matching" : "total"}` : ""}</span>
        </div>
        <div className="flex items-center gap-2">
          <div role="group" aria-label="View" className="inline-flex rounded-lg border bg-card p-0.5">
            {([["table", "Table", Rows3], ["board", "Board", Columns3]] as const).map(([v, label, Icon]) => {
              const active = (v === "board") === board;
              return (
                <button
                  key={v}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setParams({ view: v === "board" ? "board" : null }, true)}
                  className={`inline-flex min-h-11 items-center gap-1.5 rounded-md px-3 text-[0.8125rem] transition-colors md:min-h-7 ${active ? "bg-primary/10 font-medium text-primary" : "text-muted-foreground hover:text-foreground"}`}
                >
                  <Icon className="size-4" /> {label}
                </button>
              );
            })}
          </div>
          <Button className="max-md:hidden" onClick={openAdd}>
            <Plus /> Add application
          </Button>
        </div>
      </div>

      {/* Filters */}
      <div className="grid gap-2 md:flex md:flex-wrap md:items-center">
        <SearchBox
          ref={searchRef}
          q={q}
          onSearch={(v) => {
            setSearch(v);
            setParams({}); // back to the first page
          }}
        />
        <div className="grid grid-cols-2 gap-2 md:contents">
          <MultiFilter label="Status" options={STATUSES} selected={statuses} onChange={(v) => setParams({ status: v })} />
          <MultiFilter label="Platform" options={PLATFORMS} selected={platforms} onChange={(v) => setParams({ platform: v })} />
        </div>
        <div className="grid grid-cols-2 gap-2 md:flex md:items-center">
          <Input type="date" aria-label="Applied from" value={from} onChange={(e) => setParams({ from: e.target.value || null })} className="md:w-40" />
          <Input type="date" aria-label="Applied to" value={to} onChange={(e) => setParams({ to: e.target.value || null })} className="md:w-40" />
        </div>
        <div className={board ? "hidden" : "md:hidden"}>
          <Select
            items={SORT_OPTIONS}
            value={SORT_OPTIONS.some((o) => o.value === sortValue) ? sortValue : "date_applied:desc"}
            onValueChange={(v) => {
              const [s, o] = (v ?? "date_applied:desc").split(":");
              setParams({ sort: s, order: o });
            }}
          >
            <SelectTrigger className="w-full" aria-label="Sort by">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SORT_OPTIONS.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {hasFilters && (
          <Button variant="ghost" onClick={clearFilters}>
            <X /> Clear
          </Button>
        )}
      </div>

      {due && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex h-11 items-center gap-1.5 rounded-full border border-amber-500/30 md:h-8 bg-amber-500/10 pl-3 pr-1 text-xs font-medium text-amber-800 dark:text-amber-300">
            <MailWarning className="size-3.5" /> Follow-up due
            <button
              type="button"
              aria-label="Remove follow-up filter"
              onClick={() => setParams({ due: null })}
              className="-my-px inline-flex size-11 items-center justify-center rounded-full hover:bg-amber-500/20 md:size-6"
            >
              <X className="size-3.5" />
            </button>
          </span>
          <span className="meta">Direct Email applications with no reply since you last wrote.</span>
        </div>
      )}

      {error && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          <span>Could not load applications: {error}</span>
          <Button variant="outline" onClick={() => setReloadTick((n) => n + 1)}>
            Retry
          </Button>
        </div>
      )}

      {board && <KanbanBoard filters={{ q, statuses, platforms, from, to, due }} />}

      {/* Loading skeletons */}
      {!board && loading && !data && (
        <div className="grid gap-2">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-16 w-full md:h-10" />
          ))}
        </div>
      )}

      {/* Empty state */}
      {!board && data && data.items.length === 0 && !error && (
        <div className="surface grid justify-items-center gap-1 px-6 py-12 text-center">
          <SearchX className="mb-1 size-6 text-muted-foreground" />
          <p className="section-title">
            {due && !q && !statuses.length && !platforms.length && !from && !to
              ? "No follow-ups due"
              : hasFilters
                ? "No applications match these filters"
                : "No applications yet"}
          </p>
          <p className="max-w-sm text-sm text-muted-foreground">
            {due
              ? "Every Direct Email application has either had a reply or a recent message from you."
              : hasFilters
                ? "Try removing a filter or searching for something else."
                : "Add one by hand, or run a Gmail sync and confirmation emails will create them for you."}
          </p>
          <div className="mt-3">
            {hasFilters ? (
              <Button variant="outline" onClick={clearFilters}>
                Clear filters
              </Button>
            ) : (
              <Button onClick={openAdd}>
                <Plus /> Add application
              </Button>
            )}
          </div>
        </div>
      )}

      {!board && data && data.items.length > 0 && (
        <div className={loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
          {/* Laptop: table */}
          <div className="surface @container hidden overflow-hidden md:block">
            <Table>
              <TableHeader>
                <TableRow className="bg-muted/40 hover:bg-muted/40">
                  {COLUMNS.map((c) => (
                    <TableHead key={c.key} className={`h-9 text-xs ${c.cls}`} aria-sort={sort === c.key ? (order === "asc" ? "ascending" : "descending") : undefined}>
                      <button type="button" className="inline-flex items-center gap-1 font-medium hover:text-foreground" onClick={() => toggleSort(c.key)}>
                        {c.label}
                        {sort === c.key && (order === "asc" ? <ArrowUp className="size-3.5" /> : <ArrowDown className="size-3.5" />)}
                      </button>
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((a) => (
                  <TableRow key={a.app_code} className="cursor-pointer text-[0.8125rem]" onClick={() => router.push(`/applications/${a.app_code}`)}>
                    <TableCell className="font-mono text-xs text-muted-foreground">{a.app_code}</TableCell>
                    <TableCell className="max-w-56 truncate font-medium">
                      <Link href={`/applications/${a.app_code}`} className="hover:underline" onClick={(e) => e.stopPropagation()}>
                        {a.company}
                      </Link>
                      {a.status_locked && <Lock className="ml-1.5 inline size-3 text-muted-foreground" aria-label="Status locked" />}
                    </TableCell>
                    <TableCell className="max-w-64 truncate">{a.role}</TableCell>
                    <TableCell className="hidden @4xl:table-cell">{a.platform}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap items-center gap-1">
                        <StatusChip status={a.display_status} />
                        {a.undelivered && <NotDelivered />}
                      </div>
                    </TableCell>
                    <TableCell className="tabular-nums">{formatDate(a.date_applied)}</TableCell>
                    <TableCell className="hidden tabular-nums @4xl:table-cell">{formatDate(a.last_update_date)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          {/* Mobile: cards */}
          <ul className="grid gap-2 md:hidden">
            {data.items.map((a) => (
              <li key={a.app_code}>
                <Link href={`/applications/${a.app_code}`} className="surface grid min-h-16 gap-1 p-3 active:bg-accent">
                  <div className="flex items-start justify-between gap-2">
                    <span className="min-w-0 font-medium [overflow-wrap:anywhere]">
                      {a.company}
                      {a.status_locked && <Lock className="ml-1.5 inline size-3 text-muted-foreground" aria-label="Status locked" />}
                    </span>
                    <span className="flex shrink-0 flex-col items-end gap-1">
                      <StatusChip status={a.display_status} />
                      {a.undelivered && <NotDelivered />}
                    </span>
                  </div>
                  <div className="text-[0.8125rem] text-muted-foreground">{a.role}</div>
                  <div className="flex justify-between gap-2 text-xs text-muted-foreground">
                    <span>
                      {a.app_code} · {a.platform}
                    </span>
                    <span>Applied {formatDate(a.date_applied)}</span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>

          {/* Pagination */}
          {pages > 1 && (
            <div className="mt-4 flex items-center justify-between gap-2">
              <span className="meta tabular-nums">
                {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="icon" aria-label="Previous page" disabled={page <= 1} onClick={() => setParams({ page: String(page - 1) }, true)}>
                  <ChevronLeft />
                </Button>
                <span className="text-xs tabular-nums">
                  {page} / {pages}
                </span>
                <Button variant="outline" size="icon" aria-label="Next page" disabled={page >= pages} onClick={() => setParams({ page: String(page + 1) }, true)}>
                  <ChevronRight />
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
