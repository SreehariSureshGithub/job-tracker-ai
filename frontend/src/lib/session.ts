/**
 * Who this page belongs to. Everything the app keeps in memory (stores, caches, open dialogs, half-typed text) is that
 * person's, and the one sure way to drop all of it is a full page load: that is how the page is left, never a
 * client-side navigation. Nothing here is written to storage.
 */
import { DEMO } from "@/lib/demo";
import { setTimeZone } from "@/lib/format";

/** GET /auth/me. A backend from before separate accounts sends no `id`, `role` or `time_zone`. */
export type User = {
  id?: string;
  email: string;
  name: string | null;
  picture?: string | null;
  role?: "owner" | "member";
  time_zone?: string;
};

let person: string | null = null;

/**
 * Take over an answer of /auth/me. False: it is somebody else than the person this page was filled for, and the page
 * must be left. The demo has no accounts and stays on Dubai time.
 */
export function enterSession(user: User): boolean {
  if (DEMO) return true;
  if (person !== null && user.id !== person) return false;
  person = user.id ?? null;
  setTimeZone(user.time_zone);
  return true;
}

/** Sent with every data request, so an old tab is refused once somebody else has signed in on this browser. */
export const personHeaders = (): Record<string, string> => (person ? { "X-ApplTrack-User": person } : {});

/**
 * Go elsewhere with a full page load, which ends every bit of state above. What is on screen goes at once: the load may
 * take long, or never come. The whole document, not the body: that one comes back when a page is uncovered (auth-gate).
 */
export const leavePage = (to: "/" | "/login") => {
  document.documentElement.style.display = "none";
  window.location.replace(to);
};

/**
 * What the tabs of one browser tell each other: somebody signed out; the login page is open (somebody else may be about
 * to sign in); this is who a tab found signed in. The id stays in memory, between pages of this site.
 */
export type SessionNews = { kind: "left" } | { kind: "login" } | { kind: "here"; person: string | null };

const channel = typeof window !== "undefined" && "BroadcastChannel" in window ? new BroadcastChannel("jt.session") : null;
const tell = (news: SessionNews) => channel?.postMessage(news);

export const announceSignedOut = () => tell({ kind: "left" });
export const announceLogin = () => tell({ kind: "login" });
export const announceHere = () => tell({ kind: "here", person });

/** Is this news of somebody other than the person this page was filled for? */
export const isSomebodyElse = (other: string | null) => person !== null && other !== null && other !== person;

export function onSessionNews(hear: (news: SessionNews) => void): () => void {
  const listen = (e: MessageEvent<SessionNews>) => hear(e.data);
  channel?.addEventListener("message", listen);
  return () => channel?.removeEventListener("message", listen);
}

// A page brought back from the back/forward cache would show what it held when it was left: it is hidden on the way
// out and loaded afresh on the way back.
if (typeof window !== "undefined" && !DEMO) {
  window.addEventListener("pagehide", (e) => {
    if (e.persisted) document.documentElement.style.visibility = "hidden";
  });
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) window.location.reload();
  });
}
