"use client";

import { useEffect, useState } from "react";
import { ChevronDown } from "lucide-react";

import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { ReviewEmailText, ReviewItem } from "@/lib/types";
import { cn } from "@/lib/utils";

/**
 * The e-mail behind a review item, read while filling in the form. Beside it on a laptop; above it, collapsible, on a
 * phone. The text is untrusted: it is only ever rendered as a text node. `foldable` false: whoever shows it has its own
 * button for closing it.
 */
export function ReviewEmailPanel({ item, foldable = true }: { item: ReviewItem; foldable?: boolean }) {
  const [mail, setMail] = useState<ReviewEmailText | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(true);

  useEffect(() => {
    const ctrl = new AbortController();
    api<ReviewEmailText>(`/review/${item.id}/email`, { signal: ctrl.signal })
      .then(setMail)
      .catch((e: Error) => {
        if (e.name !== "AbortError") setFailed(true);
      });
    return () => ctrl.abort();
  }, [item.id]);

  const subject = mail?.subject || item.email?.subject || item.payload.subject || "(no subject)";
  const from = mail?.from ?? item.email?.from_address;
  const at = mail?.received_at ?? item.email?.received_at;
  // if the request itself failed, the summary the list already holds is still worth showing
  const text = mail ? mail.text : failed ? (item.email?.summary ?? item.payload.summary ?? "") : null;
  const disconnected = mail?.gmail_connected === false;
  const summaryOnly = !disconnected && (failed || mail?.source === "summary");

  return (
    <section aria-label="The e-mail" className="rounded-lg border bg-muted/40">
      <h3 className={cn("px-3 pt-2 text-xs font-medium text-muted-foreground", foldable && "hidden md:block")}>The e-mail</h3>
      {foldable && (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={`mail-${item.id}`}
          onClick={() => setOpen((o) => !o)}
          className="flex min-h-11 w-full items-center justify-between gap-2 px-3 text-left font-medium md:hidden"
        >
          {open ? "Hide the e-mail" : "Show the e-mail"}
          <ChevronDown aria-hidden className={cn("size-4 transition-transform", open && "rotate-180")} />
        </button>
      )}
      <div id={`mail-${item.id}`} className={cn("grid gap-2 px-3 pt-1 pb-3 text-[0.8125rem]", !open && "max-md:hidden")}>
        <div className="grid gap-0.5 [overflow-wrap:anywhere]">
          <div className="font-medium">{subject}</div>
          <div className="text-xs text-muted-foreground">
            {from ? `From: ${from}` : ""}
            {at ? ` · ${formatDateTime(at)}` : ""}
          </div>
        </div>
        {disconnected && (
          <p className="rounded-md bg-muted px-2 py-1.5 text-xs">Gmail is not connected, so this is the stored summary.</p>
        )}
        {summaryOnly && (
          <p className="rounded-md bg-amber-500/10 px-2 py-1.5 text-xs text-amber-900 dark:text-amber-200">
            Only the stored summary is available, not the full e-mail.
          </p>
        )}
        {text === null ? (
          <p role="status" className="text-muted-foreground">
            Loading the e-mail…
          </p>
        ) : (
          <div
            tabIndex={0}
            role="region"
            aria-label="E-mail text"
            className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-md border bg-background p-2 [overflow-wrap:anywhere] md:max-h-[55vh]"
          >
            {text || "No text is stored for this e-mail."}
          </div>
        )}
      </div>
    </section>
  );
}
