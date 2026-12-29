"use client";

import { useState } from "react";

import { useUser } from "@/components/auth-gate";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { browserTimeZone } from "@/lib/format";
import { announceSessionChange } from "@/lib/session";

/** The person's time zone. Absent in the demo and on a backend from before separate accounts. */
export function TimeZoneSection() {
  const user = useUser();
  if (DEMO || !user?.id || !user.time_zone) return null;
  return <TimeZoneForm saved={user.time_zone} />;
}

function TimeZoneForm({ saved }: { saved: string }) {
  const [zone, setZone] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const browser = browserTimeZone();
  // a browser may call a zone by an older name than the list does: both are kept as choices
  const zones = [...new Set([saved, browser, ...Intl.supportedValuesOf("timeZone")])].sort();

  async function save(next: string) {
    setBusy(true);
    setFailure(null);
    try {
      await api("/auth/me", { method: "PATCH", body: { time_zone: next } });
      announceSessionChange();
      // every date, week and reminder on screen was made for the old zone: start again, back in Settings
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- a full load on purpose
      window.location.assign("/settings");
    } catch (e) {
      setFailure((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">
        <label htmlFor="time-zone">Time zone</label>
      </h3>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <select
          id="time-zone"
          value={zone}
          disabled={busy}
          onChange={(e) => setZone(e.target.value)}
          className="h-11 w-full min-w-0 rounded-lg border border-input bg-background px-2.5 text-base outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 sm:w-64 md:h-8 md:text-sm"
        >
          {zones.map((z) => (
            <option key={z} value={z}>
              {z.replaceAll("_", " ")}
            </option>
          ))}
        </select>
        <Button disabled={busy || zone === saved} onClick={() => void save(zone)}>
          Save
        </Button>
      </div>
      {browser && browser !== saved && (
        <Button variant="outline" className="h-auto min-h-11 w-fit max-w-full whitespace-normal text-left md:min-h-8" disabled={busy} onClick={() => void save(browser)}>
          Use this browser’s ({browser.replaceAll("_", " ")})
        </Button>
      )}
      {failure && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          Could not save: {failure}
        </p>
      )}
      <p className="meta">Dates, reminders and weeks follow this zone.</p>
    </section>
  );
}
