"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Bell, CalendarClock, ClipboardCheck, FileCode2, MailWarning, MessageSquareText } from "lucide-react";

import { APPLICATIONS_CHANGED } from "@/components/add-application";
import { StatusChip } from "@/components/status-chip";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { api } from "@/lib/api";
import { REVIEW_CHANGED } from "@/lib/events";
import { relativeTime } from "@/lib/format";
import type { NotificationItem } from "@/lib/types";
import { useMedia } from "@/lib/use-media";
import { cn } from "@/lib/utils";

const ICON: Record<NotificationItem["kind"], React.ElementType> = {
  interview: CalendarClock,
  assessment: FileCode2,
  reply: MessageSquareText,
  review: ClipboardCheck,
  followup: MailWarning,
};
const TONE: Record<NotificationItem["kind"], string> = {
  interview: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
  assessment: "bg-sky-500/10 text-sky-700 dark:text-sky-400",
  reply: "bg-primary/10 text-primary",
  review: "bg-amber-500/10 text-amber-700 dark:text-amber-400",
  followup: "bg-muted text-muted-foreground",
};

function useNotifications() {
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const load = useCallback(() => {
    api<{ unread: number; items: NotificationItem[] }>("/notifications")
      .then((r) => setItems(r.items))
      .catch(() => {});
  }, []);
  useEffect(() => {
    api<{ unread: number; items: NotificationItem[] }>("/notifications")
      .then((r) => setItems(r.items))
      .catch(() => {});
    // A finished sync fires both events at once: reload once for the pair, not twice.
    let soon: ReturnType<typeof setTimeout> | undefined;
    const reload = () => {
      clearTimeout(soon);
      soon = setTimeout(load, 50);
    };
    window.addEventListener(REVIEW_CHANGED, reload);
    window.addEventListener(APPLICATIONS_CHANGED, reload);
    const t = setInterval(load, 5 * 60_000);
    return () => {
      window.removeEventListener(REVIEW_CHANGED, reload);
      window.removeEventListener(APPLICATIONS_CHANGED, reload);
      clearInterval(t);
      clearTimeout(soon);
    };
  }, [load]);
  return { items, setItems };
}

function List({ items, fresh, onPick }: { items: NotificationItem[] | null; fresh: Set<string>; onPick: () => void }) {
  if (!items) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (!items.length)
    return (
      <div className="grid justify-items-center gap-1 px-4 py-8 text-center">
        <Bell className="size-5 text-muted-foreground" />
        <p className="text-sm font-medium">You&apos;re all caught up</p>
        <p className="text-xs text-muted-foreground">Interview invites, recruiter questions, reviews and due follow-ups show up here.</p>
      </div>
    );
  return (
    <ul className="grid gap-0.5">
      {items.map((n) => {
        const Icon = ICON[n.kind];
        return (
          <li key={n.id}>
            <Link
              href={n.href}
              onClick={onPick}
              className="flex min-h-11 gap-3 rounded-md px-2.5 py-2 hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
            >
              <span className={cn("mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-full", TONE[n.kind])}>
                <Icon className="size-3.5" />
              </span>
              <span className="grid min-w-0 flex-1 gap-0.5">
                <span className="flex items-start gap-2">
                  <span className={cn("min-w-0 flex-1 text-sm leading-snug [overflow-wrap:anywhere]", fresh.has(n.id) && "font-semibold")}>{n.title}</span>
                  {fresh.has(n.id) && <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" aria-label="new" />}
                </span>
                {n.detail && <span className="line-clamp-2 text-xs text-muted-foreground">{n.detail}</span>}
                <span className="flex items-center gap-2 text-[0.6875rem] text-muted-foreground">
                  {n.at && relativeTime(n.at)}
                  {n.status && <StatusChip status={n.status} className="px-1.5 py-0 text-[0.625rem]" />}
                </span>
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/** Action-needed notifications only. Opening the bell marks what it shows as read (stored server-side). */
export function NotificationsBell() {
  const { items, setItems } = useNotifications();
  const [open, setOpen] = useState(false);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const desktop = useMedia("(min-width: 768px)", true);
  const unread = items?.filter((i) => !i.read).length ?? 0;

  function onOpenChange(next: boolean) {
    setOpen(next);
    if (next && items) {
      const unreadItems = items.filter((i) => !i.read);
      setFresh(new Set(unreadItems.map((i) => i.id))); // keep the "new" dots visible while the panel is open
      // the follow-up group is read when each follow-up in it has been seen
      const ids = unreadItems.flatMap((i) => i.member_ids ?? [i.id]);
      if (ids.length) {
        setItems(items.map((i) => ({ ...i, read: true })));
        api("/notifications/read", { method: "POST", body: { ids } }).catch(() => {});
      }
    }
  }

  const trigger = (
    <>
      <Bell className="size-[1.125rem]" />
      {unread > 0 && (
        <span className="absolute right-1 top-1 inline-flex min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[0.625rem] font-semibold leading-4 text-primary-foreground">
          {unread > 99 ? "99+" : unread}
        </span>
      )}
    </>
  );
  const triggerCls = "relative inline-flex size-11 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground data-[popup-open]:bg-accent md:size-9";
  const label = unread ? `Notifications, ${unread} unread` : "Notifications";
  const header = (
    <div className="flex items-center justify-between px-2.5 pb-1 pt-1.5">
      <span className="section-title">Notifications</span>
      <span className="meta">{items?.length ? `${items.length} need${items.length === 1 ? "s" : ""} you` : ""}</span>
    </div>
  );

  if (desktop)
    return (
      <Popover open={open} onOpenChange={onOpenChange}>
        <PopoverTrigger aria-label={label} className={triggerCls}>
          {trigger}
        </PopoverTrigger>
        <PopoverContent align="end" sideOffset={6} className="max-h-[70vh] w-96 gap-1 overflow-y-auto p-1.5">
          {header}
          <List items={items} fresh={fresh} onPick={() => setOpen(false)} />
        </PopoverContent>
      </Popover>
    );
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetTrigger aria-label={label} className={triggerCls}>
        {trigger}
      </SheetTrigger>
      <SheetContent side="bottom" showCloseButton={false} className="max-h-[80dvh] gap-1 overflow-y-auto rounded-t-2xl px-2 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
        <SheetTitle className="sr-only">Notifications</SheetTitle>
        <div className="mx-auto mb-1 h-1 w-10 rounded-full bg-muted" />
        {header}
        <List items={items} fresh={fresh} onPick={() => setOpen(false)} />
      </SheetContent>
    </Sheet>
  );
}
