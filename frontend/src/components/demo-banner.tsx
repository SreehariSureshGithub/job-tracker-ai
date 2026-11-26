"use client";

import { useState } from "react";
import { FlaskConical, RotateCcw } from "lucide-react";
import { toast } from "sonner";

import { api } from "@/lib/api";
import { DEMO } from "@/lib/demo";

/** Put the visitor's demo copy back to the original invented data. */
export function useDemoReset() {
  const [busy, setBusy] = useState(false);
  async function reset() {
    setBusy(true);
    try {
      await api("/demo/reset", { method: "POST" });
      window.location.reload(); // simplest way to drop every cached view of the old copy
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  }
  return { reset, busy };
}

/** A slim strip on every page of the demo build, so no screenshot can be mistaken for real data. */
export function DemoBanner() {
  const { reset, busy } = useDemoReset();
  if (!DEMO) return null;
  return (
    <div role="note" className="flex items-center gap-2 border-b border-primary/20 bg-primary/[0.06] px-3 py-1.5 text-xs text-foreground md:px-6">
      <FlaskConical className="size-3.5 shrink-0 text-primary" />
      <span className="min-w-0 flex-1">
        <strong className="font-semibold">Demo.</strong> Every name, company and e-mail is invented.
        <span className="hidden sm:inline"> Your changes are private to this browser and reset after an hour idle.</span>
      </span>
      <button
        type="button"
        onClick={() => void reset()}
        disabled={busy}
        className="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-md px-2 font-medium text-primary hover:bg-primary/10 disabled:opacity-60 md:min-h-7"
      >
        <RotateCcw className="size-3.5" /> Reset
      </button>
    </div>
  );
}
