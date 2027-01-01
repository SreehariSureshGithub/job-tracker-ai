/**
 * What the app knows about Gmail, shared by the Settings card, the account menu and the sync bar, so that disconnecting
 * in one place changes all of them. A backend that does not send `state` (or `gmail` in /sync/status) is the version
 * before "Disconnect Gmail": there is then no `link`, and everything behaves as it did.
 */
import { useSyncExternalStore } from "react";

import { API_URL, api } from "@/lib/api";

/** Whether there is a connection at all. One that has expired still counts as "connected" here. */
export type GmailLink = "connected" | "disconnected" | "not_connected";

/** GET /gmail/status, and the answer of POST /gmail/disconnect. */
export type GmailStatus = {
  connected: boolean;
  reconnect_required?: boolean;
  reason?: string;
  email?: string;
  messages_total?: number;
  threads_total?: number;
  state?: GmailLink | "reconnect" | "unreachable";
  expected_email?: string;
  since?: string | null;
  withdrawn?: boolean | null;
  reminders_paused_on?: string | null;
  /** to the owner only: the same account sends the invitation e-mails */
  also_sends?: boolean;
};

type Store = { status: GmailStatus | null; error: string | null; link: GmailLink | null };

const EMPTY: Store = { status: null, error: null, link: null };
let store = EMPTY;
let checkedAt = 0;
let latest = 0; // an answer that was overtaken (by a newer check, or by a disconnect) is dropped
const listeners = new Set<() => void>();

function set(next: Partial<Store>) {
  store = { ...store, ...next };
  listeners.forEach((l) => l());
}

const linkOf = (s: GmailStatus): GmailLink | null =>
  !s.state ? null : s.state === "disconnected" || s.state === "not_connected" ? s.state : "connected";

export function setGmailStatus(status: GmailStatus) {
  latest++;
  checkedAt = Date.now();
  set({ status, error: null, link: linkOf(status) });
}

/** Ask the backend, unless it was asked within `maxAgeMs`: each check refreshes the Google token and asks Gmail. */
export function loadGmail(maxAgeMs = 60_000): Promise<unknown> {
  if (Date.now() - checkedAt < maxAgeMs) return Promise.resolve();
  checkedAt = Date.now();
  const mine = ++latest;
  set({ error: null });
  return api<GmailStatus>("/gmail/status")
    .then((s) => mine === latest && setGmailStatus(s))
    .catch((e: Error) => mine === latest && set({ status: null, error: e.message }));
}

/** Check again from the start, with nothing old on screen meanwhile. */
export function retryGmail() {
  set({ status: null });
  void loadGmail(0);
}

/**
 * A sync has run through. After a reconnect, that first one ends the reminder pause: ask again if the status still holds
 * a pause, or is still on its way. Returns whether a pause was on.
 */
export function gmailSyncFinished(): boolean {
  const paused = !!store.status?.reminders_paused_on;
  if (paused || (store.link && !store.status)) void loadGmail(0);
  return paused;
}

/** From /sync/status, which only reads the database. If the full answer disagrees, it is out of date. */
export function setGmailLink(link: GmailLink) {
  const known = store.status && linkOf(store.status);
  set({ link });
  if (known && known !== link) void loadGmail(0);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useGmail(): Store {
  return useSyncExternalStore(
    subscribe,
    () => store,
    () => EMPTY,
  );
}

export const notConnected = (link: GmailLink | null | undefined) => link === "disconnected" || link === "not_connected";

/** Where "Connect / Reconnect Gmail" goes. The old backend only has the sign-in address, which grants Gmail too. */
export const connectUrl = (link: GmailLink | null) => `${API_URL}/auth/${link ? "connect-gmail" : "login"}`;
