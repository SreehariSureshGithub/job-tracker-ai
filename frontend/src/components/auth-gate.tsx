"use client";

import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { ApiError, api } from "@/lib/api";
import { markAuthReady } from "@/lib/auth-ready";
import { DEMO } from "@/lib/demo";
import { type User, announceHere, announceSignedOut, enterSession, firstWelcome, isSomebodyElse, leavePage, onSessionNews } from "@/lib/session";

const UserCtx = createContext<User | null>(null);
export const useUser = () => useContext(UserCtx);

/** Whether this backend knows joining and privacy (it sends `welcome`). The demo and older backends show none of it. */
export function useJoining(): boolean {
  const user = useUser();
  return !DEMO && typeof user?.welcome === "boolean";
}

/** Also notes the visit, when it is the welcome page itself that is open. */
function sendToWelcome(user: User): boolean {
  if (DEMO || user.welcome !== true || !user.id) return false;
  return firstWelcome(user.id) && window.location.pathname !== "/welcome";
}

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
    announceSignedOut();
    leavePage("/login");
  }
  return { signOut, busy };
}

/** Whether the page is covered: the answer to "who is signed in?" is awaited, or could not be had. */
type Cover = null | "asking" | "unanswered";

/**
 * Somebody may sign out, or somebody else sign in, in another tab of this browser.
 * - Another tab signed out, or found another person signed in: this page is left at once.
 * - Another tab showed the login page: the person may be about to change. The page is covered and stays covered until
 *   /auth/me has said that it is still the same person, asked when this tab is looked at.
 * - Otherwise it asks again whenever it is looked at, and an answer that does not come changes nothing: a lost network
 *   or a sleeping server must not blank the page of somebody who is working.
 */
function useSamePersonCheck(): { cover: Cover; retry: () => void } {
  const [cover, setCover] = useState<Cover>(null);
  const retry = useRef(() => {});
  useEffect(() => {
    if (DEMO) return;
    let asking = false;
    let suspected = false;
    let doubts = 0; // an answer asked for before the latest doubt says nothing about it
    const check = () => {
      if (asking) return;
      asking = true;
      const asked = doubts;
      if (suspected) setCover("asking");
      api<User>("/auth/me")
        .then((u) => {
          if (!enterSession(u)) return leavePage("/");
          if (asked !== doubts) return;
          suspected = false;
          setCover(null);
        })
        .catch((e: Error) => {
          if (e instanceof ApiError && e.status === 401) leavePage("/login");
          else if (suspected) setCover("unanswered");
        })
        .finally(() => {
          asking = false;
          if (asked !== doubts && document.hasFocus()) check();
        });
    };
    retry.current = check;
    const looked = () => {
      if (document.visibilityState === "visible") check();
    };
    const off = onSessionNews((news) => {
      if (news.kind === "left") leavePage("/login");
      else if (news.kind === "here") {
        if (isSomebodyElse(news.person)) leavePage("/");
        else check();
      } else {
        suspected = true;
        doubts++;
        setCover("asking");
        if (document.hasFocus()) check();
      }
    });
    window.addEventListener("focus", looked);
    document.addEventListener("visibilitychange", looked);
    return () => {
      off();
      window.removeEventListener("focus", looked);
      document.removeEventListener("visibilitychange", looked);
    };
  }, []);
  return { cover, retry: () => retry.current() };
}

/**
 * Stands in place of the whole page, dialogs and messages included: the body is not shown at all, and this is outside
 * it. Nothing of the page is unmounted, so the same person finds it as it was.
 */
function CoverView({ cover, retry }: { cover: Exclude<Cover, null>; retry: () => void }) {
  // A place of its own beside the body: React puts what is portalled into <html> itself inside the body.
  const [host] = useState(() => document.createElement("div"));
  useLayoutEffect(() => {
    const at = window.scrollY;
    document.body.style.display = "none";
    document.documentElement.append(host);
    return () => {
      host.remove();
      document.body.style.display = "";
      window.scrollTo(0, at);
    };
  }, [host]);
  return createPortal(
    <div className="fixed inset-0 grid place-content-center justify-items-center gap-3 bg-background p-6 text-center font-sans text-sm text-foreground">
      <p role="status">{cover === "asking" ? "Checking who is signed in…" : "Could not check who is signed in."}</p>
      {cover === "unanswered" && (
        <Button variant="outline" className="h-11 md:h-8" onClick={retry}>
          Try again
        </Button>
      )}
    </div>,
    host,
  );
}

/**
 * Verifies the session. It always renders `children` (so every page is part of the static shell); `api()`
 * holds back all data requests until this check passes, and an invalid session redirects to /login.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busyUntil, setBusyUntil] = useState<number | null>(null);
  const { cover, retry } = useSamePersonCheck();

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const check = () =>
      api<User>("/auth/me")
        .then((u) => {
          if (!enterSession(u)) return leavePage("/");
          // before any data is asked for, so the app's automatic sync has not started
          if (sendToWelcome(u)) return leavePage("/welcome");
          setBusyUntil(null);
          setUser(u);
          markAuthReady(); // only now: the zone and the person are known before the first data arrives
          announceHere();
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

  return (
    <UserCtx.Provider value={user}>
      {children}
      {cover && <CoverView cover={cover} retry={retry} />}
    </UserCtx.Provider>
  );
}
