"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, TriangleAlert } from "lucide-react";

import { Avatar, ThemeSwitch } from "@/components/account-menu";
import { useDemoReset } from "@/components/demo-banner";
import { useSignOut, useUser } from "@/components/auth-gate";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { API_URL, api } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { cn } from "@/lib/utils";

type GmailStatus =
  | { connected: true; email: string; messages_total: number; threads_total: number }
  | { connected: false; reconnect_required: boolean; reason: string };

export function GmailCard() {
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
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Connection</h3>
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
          <p className="flex min-w-0 items-start gap-2 text-[0.8125rem]">
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              Connected as <strong>{status.email}</strong> (read-only)
            </span>
          </p>
          <p className="meta">
            Mailbox: {status.messages_total.toLocaleString()} messages in {status.threads_total.toLocaleString()} threads.
          </p>
        </>
      )}
      {status && !status.connected && status.reconnect_required && (
        <>
          <p className="flex items-start gap-2 rounded-md bg-amber-500/10 p-3 text-[0.8125rem] text-amber-900 dark:text-amber-200">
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

export function AccountSection() {
  const user = useUser();
  const signOut = useSignOut();
  const demo = useDemoReset();
  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Signed in as</h3>
      <div className="flex min-w-0 flex-wrap items-center gap-3">
        <Avatar size={40} />
        <div className="grid min-w-[10rem] flex-1 leading-tight">
          <span className="truncate text-sm font-medium">{user?.name || "Signed in"}</span>
          <span className="meta [overflow-wrap:anywhere]">{user?.email}</span>
        </div>
        {DEMO ? (
          <Button variant="outline" size="sm" className="h-11 w-full shrink-0 sm:w-auto md:h-8" disabled={demo.busy} onClick={() => void demo.reset()}>
            Reset demo data
          </Button>
        ) : (
          <Button variant="outline" size="sm" className="h-11 w-full shrink-0 sm:w-auto md:h-8" onClick={signOut}>
            Sign out
          </Button>
        )}
      </div>
    </section>
  );
}

export function AppearanceSection() {
  return (
    <section className="surface grid min-w-0 gap-3 p-4">
      <h3 className="section-title">Theme</h3>
      <ThemeSwitch className="max-w-sm" />
      <p className="meta">System follows your computer&apos;s light or dark setting.</p>
    </section>
  );
}
