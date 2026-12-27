import { MailX } from "lucide-react";

import { cn } from "@/lib/utils";
import type { Status } from "@/lib/types";

// green = interview/offer, blue = in progress, grey = waiting, amber = ghosted, red = rejected.
// The label is always shown, so colour is never the only signal.
const STYLES: Record<Status, string> = {
  "Waiting for Reply": "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300",
  "Under Review": "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300",
  "Moved to Next Stage": "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300",
  "Interview Scheduled": "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300",
  Offer: "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300",
  Rejected: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300",
  Withdrawn: "bg-transparent text-zinc-500 ring-1 ring-zinc-300 dark:text-zinc-400 dark:ring-zinc-700",
  Ghosted: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
};

export function StatusChip({ status, className }: { status: Status; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium",
        STYLES[status],
        className,
      )}
    >
      {status}
    </span>
  );
}

/** The application e-mail bounced. Shown beside the real status, never instead of it. */
export function NotDelivered({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[0.6875rem] font-medium text-red-700 ring-1 ring-red-300 dark:text-red-300 dark:ring-red-800",
        className,
      )}
    >
      <MailX aria-hidden className="size-3" />
      Not delivered
    </span>
  );
}
