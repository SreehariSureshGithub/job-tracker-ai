"use client";

import Link from "next/link";
import { X } from "lucide-react";

import { StatusChip } from "@/components/status-chip";
import { useSync } from "@/components/sync-provider";
import { Button } from "@/components/ui/button";
import type { AwayItem } from "@/lib/types";

// Interviews first; the rest in order of how much they move your search.
const GROUPS: { match: (i: AwayItem) => boolean; title: string; icon: string }[] = [
  { match: (i) => i.classification === "Interview", title: "Interview invitations", icon: "🎉" },
  { match: (i) => i.classification === "Assessment", title: "Assessments", icon: "📝" },
  { match: (i) => i.classification === "Recruiter Reply", title: "Recruiter replies", icon: "💬" },
  { match: (i) => i.classification === "Rejection", title: "Rejections", icon: "✉️" },
];

function Row({ i }: { i: AwayItem }) {
  const name = i.company ? `${i.company}${i.role ? ` · ${i.role}` : ""}` : i.subject || "Unmatched email";
  return (
    <li className="grid gap-1 rounded-lg border bg-background p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {i.app_code ? (
          <Link
            href={`/applications/${i.app_code}`}
            className="inline-flex min-h-11 items-center font-medium underline-offset-2 hover:underline md:min-h-0"
          >
            {name}
          </Link>
        ) : (
          <span className="font-medium">{name}</span>
        )}
        {i.status_from && i.status_to && (
          <span className="flex items-center gap-1 text-xs text-muted-foreground">
            <StatusChip status={i.status_from} /> → <StatusChip status={i.status_to} />
          </span>
        )}
        {i.needs_review && (
          <Link
            href="/review"
            className="inline-flex min-h-11 items-center rounded-full bg-amber-100 px-3 text-xs font-medium text-amber-800 md:min-h-0 md:px-2 md:py-0.5 dark:bg-amber-950 dark:text-amber-300"
          >
            needs review
          </Link>
        )}
      </div>
      {i.summary && <p className="text-muted-foreground">{i.summary}</p>}
      {i.action_needed && (
        <p>
          <span className="font-medium">Next: </span>
          {i.action_needed}
        </p>
      )}
    </li>
  );
}

/** New replies found by sync since you last dismissed this panel, grouped by type. */
export function AwayPanel() {
  const { away, dismissAway } = useSync();
  if (away.length === 0) return null;
  const groups = GROUPS.map((g) => ({ ...g, items: away.filter(g.match) })).filter((g) => g.items.length > 0);
  return (
    <section aria-label="While you were away" className="grid gap-3 rounded-xl border bg-card p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">While you were away</h2>
          <p className="text-sm text-muted-foreground">
            {away.length} new {away.length === 1 ? "reply" : "replies"} since you last looked.
          </p>
        </div>
        <Button variant="ghost" size="icon" className="size-11 md:size-8" aria-label="Dismiss" onClick={() => void dismissAway()}>
          <X />
        </Button>
      </div>
      {groups.map((g) => (
        <div key={g.title} className="grid gap-2">
          <h3 className="text-sm font-medium">
            <span aria-hidden>{g.icon}</span> {g.title} ({g.items.length})
          </h3>
          <ul className="grid gap-2">
            {g.items.map((i) => (
              <Row key={i.gmail_message_id} i={i} />
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
