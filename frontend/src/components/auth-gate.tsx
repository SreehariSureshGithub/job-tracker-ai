"use client";

import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import { markAuthReady } from "@/lib/auth-ready";

export type User = { email: string; name: string | null; picture?: string | null };

const UserCtx = createContext<User | null>(null);
export const useUser = () => useContext(UserCtx);

/** Ends the session on the server, then returns to the login page. */
export function useSignOut() {
  const router = useRouter();
  return async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  };
}

/**
 * Verifies the session. It always renders `children` (so every page is part of the static shell); `api()`
 * holds back all data requests until this check passes, and an invalid session redirects to /login.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busyUntil, setBusyUntil] = useState<number | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const check = () =>
      api<User>("/auth/me")
        .then((u) => {
          setBusyUntil(null);
          setUser(u);
          markAuthReady();
        })
        .catch((e: Error) => {
          if (stopped) return;
          if (e instanceof ApiError && e.status === 401) router.replace("/login");
          else if (e instanceof ApiError && e.status === 429) {
            // Rate limited (the public demo): wait as long as the server asks (at least 5 s, at most 2 min), then retry.
            const wait = Math.min(Math.max(e.retryAfter ?? 30, 5), 120) * 1000;
            setBusyUntil(Date.now() + wait);
            timer = setTimeout(check, wait);
          } else setFailed(e.message);
        });
    check();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [router]);

  if (busyUntil)
    return (
      <div role="status" className="mx-auto mt-24 grid max-w-md gap-1 rounded-lg border bg-card p-4 text-sm">
        <span className="font-medium">Busy right now</span>
        <span className="text-muted-foreground">
          Too many new visitors from this network in the last hour. This page will try again automatically.
        </span>
      </div>
    );

  if (failed)
    return (
      <div role="alert" className="mx-auto mt-24 max-w-md rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
        Could not reach the server: {failed}
      </div>
    );

  return <UserCtx.Provider value={user}>{children}</UserCtx.Provider>;
}
