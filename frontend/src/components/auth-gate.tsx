"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { toast } from "sonner";

import { ApiError, api } from "@/lib/api";
import { markAuthReady } from "@/lib/auth-ready";
import { DEMO } from "@/lib/demo";
import { type User, announceSessionChange, enterSession, leavePage, onSessionChange } from "@/lib/session";

const UserCtx = createContext<User | null>(null);
export const useUser = () => useContext(UserCtx);

/**
 * Ends the session on the server, then returns to the login page. Signing out never looks done when it is not: unless
 * the server says the session is over (or that there is none), the page stays and says so, as people walk away from a
 * shared browser after this. `busy` stays on while the page is being left.
 */
export function useSignOut() {
  const [busy, setBusy] = useState(false);
  async function signOut() {
    setBusy(true);
    try {
      await api("/auth/logout", { method: "POST" });
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        toast.error("Could not sign you out. Check your connection and try again.", { id: "sign-out", duration: Infinity });
        setBusy(false);
        return;
      }
    }
    announceSessionChange();
    leavePage("/login");
  }
  return { signOut, busy };
}

/**
 * Somebody may sign out, or somebody else sign in, in another tab of this browser: ask again when another tab says so
 * and whenever this one is looked at again.
 */
function useSamePersonCheck() {
  useEffect(() => {
    if (DEMO) return;
    let asking = false;
    const check = () => {
      if (asking) return;
      asking = true;
      api<User>("/auth/me")
        .then((u) => {
          if (!enterSession(u)) leavePage("/");
        })
        .catch((e: Error) => {
          if (e instanceof ApiError && e.status === 401) leavePage("/login");
        })
        .finally(() => {
          asking = false;
        });
    };
    const looked = () => {
      if (document.visibilityState === "visible") check();
    };
    const off = onSessionChange(check);
    window.addEventListener("focus", looked);
    document.addEventListener("visibilitychange", looked);
    return () => {
      off();
      window.removeEventListener("focus", looked);
      document.removeEventListener("visibilitychange", looked);
    };
  }, []);
}

/**
 * Verifies the session. It always renders `children` (so every page is part of the static shell); `api()`
 * holds back all data requests until this check passes, and an invalid session redirects to /login.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busyUntil, setBusyUntil] = useState<number | null>(null);
  useSamePersonCheck();

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const check = () =>
      api<User>("/auth/me")
        .then((u) => {
          if (!enterSession(u)) return leavePage("/");
          setBusyUntil(null);
          setUser(u);
          markAuthReady(); // only now: the zone and the person are known before the first data arrives
          announceSessionChange();
        })
        .catch((e: Error) => {
          if (stopped) return;
          if (e instanceof ApiError && e.status === 401) leavePage("/login");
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
  }, []);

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
