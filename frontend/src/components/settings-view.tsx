"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, TriangleAlert } from "lucide-react";

import { AiUsageCard } from "@/components/ai-usage-card";
import { useSignOut, useUser } from "@/components/auth-gate";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { API_URL, api } from "@/lib/api";
import { cn } from "@/lib/utils";

type GmailStatus =
  | { connected: true; email: string; messages_total: number; threads_total: number }
  | { connected: false; reconnect_required: boolean; reason: string };

function GmailCard() {
  const [status, setStatus] = useState<GmailStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setStatus(null);
    setError(null);
    api<GmailStatus>("/gmail/status")
      .then(setStatus)
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  const reconnect = (
    <a href={`${API_URL}/auth/login`} className={cn(buttonVariants(), "w-fit")}>
      Reconnect Gmail
    </a>
  );

  return (
    <section className="grid gap-3 rounded-xl border p-4">
      <h2 className="font-semibold">Gmail connection</h2>
      {error && (
        <>
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            Could not check Gmail: {error}
          </p>
          <Button variant="outline" className="w-fit" onClick={load}>
            Retry
          </Button>
        </>
      )}
      {!status && !error && <Skeleton className="h-12 w-full" />}
      {status?.connected && (
        <>
          <p className="flex items-center gap-2 text-sm">
            <CheckCircle2 className="size-4 text-green-600" />
            Connected as <strong>{status.email}</strong> (read-only)
          </p>
          <p className="text-sm text-muted-foreground">
            Mailbox: {status.messages_total.toLocaleString()} messages in {status.threads_total.toLocaleString()} threads.
          </p>
        </>
      )}
      {status && !status.connected && status.reconnect_required && (
        <>
          <p className="flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" />
            <span>
              Gmail needs to be reconnected. Google test-mode tokens expire after about 7 days, or the access was
              revoked. <span className="opacity-75">({status.reason})</span>
            </span>
          </p>
          {reconnect}
        </>
      )}
      {status && !status.connected && !status.reconnect_required && (
        <>
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {status.reason}
          </p>
          <Button variant="outline" className="w-fit" onClick={load}>
            Retry
          </Button>
        </>
      )}
    </section>
  );
}

export function SettingsView() {
  const user = useUser();
  const signOut = useSignOut();
  return (
    <div className="grid max-w-2xl gap-4">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <section className="grid gap-3 rounded-xl border p-4">
        <h2 className="font-semibold">Account</h2>
        <p className="text-sm">
          Signed in as <strong>{user?.email}</strong>
        </p>
        <Button variant="outline" className="w-fit" onClick={signOut}>
          Sign out
        </Button>
      </section>
      <GmailCard />
      <AiUsageCard />
      <p className="text-sm text-muted-foreground">Thresholds, demo mode and CSV export arrive in later steps.</p>
    </div>
  );
}
