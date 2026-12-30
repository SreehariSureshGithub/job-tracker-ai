"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";

import { PrivacyLink } from "@/components/privacy-link";
import { buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { browserTimeZone } from "@/lib/format";
import { announceLogin } from "@/lib/session";
import { cn } from "@/lib/utils";

const ERRORS: Record<string, string> = {
  denied: "Sign-in was cancelled.",
  gmail_scope: "Gmail read access is required. Tick the Gmail permission on Google’s consent screen and try again.",
  state: "The sign-in session expired. Please try again.",
  exchange: "Google sign-in failed. Please try again.",
  no_refresh_token:
    "Google did not return a refresh token. Remove this app at myaccount.google.com/permissions, then sign in again.",
};

/** Where sign-in starts. The browser's time zone goes along: a first sign-in takes it as the person's own. */
function useSignInUrl(): string {
  const zone = useSyncExternalStore(
    () => () => {},
    browserTimeZone,
    () => "", // not known while the page is prerendered
  );
  return `${API_URL}/auth/login${zone ? `?tz=${encodeURIComponent(zone)}` : ""}`;
}

/** Where a deleted account lands. */
function Deleted({ unconfirmed }: { unconfirmed: boolean }) {
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-4 px-4 py-8">
      <h1 className="text-2xl font-semibold">Your account is deleted</h1>
      <p role="status" className="text-sm text-muted-foreground">
        Your data has been removed from the app, and you are signed out.
      </p>
      {unconfirmed && (
        <p className="rounded-lg border p-3 text-sm">
          Google did not confirm that the Gmail permission was removed. You can remove it yourself in your{" "}
          <a href="https://myaccount.google.com/permissions" target="_blank" rel="noreferrer" className="inline-flex min-h-11 items-center font-medium underline underline-offset-2">
            Google account permissions
          </a>
          .
        </p>
      )}
      <PrivacyLink className="text-xs text-muted-foreground" />
    </main>
  );
}

export function LoginView() {
  const params = useSearchParams();
  const error = params.get("error");
  const deleted = params.get("deleted");
  const signIn = useSignInUrl();
  // other tabs cover what they show: somebody else may be about to sign in
  useEffect(() => {
    announceLogin();
  }, []);
  // One page for everybody who may not sign in: it says nothing about which addresses are on the list.
  const refused = error === "not_allowed";
  if (deleted) return <Deleted unconfirmed={deleted === "check"} />;
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-6 px-4 py-8">
      <div>
        <h1 className="text-2xl font-semibold">{refused ? "This account can’t use this app yet" : "Job Tracker AI"}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {refused
            ? "Ask the person who shared the app with you to add your Google address. Then sign in again."
            : "Private job-search tracker. Replies in Gmail can be matched to your applications, with read-only access."}
        </p>
      </div>
      {error && !refused && (
        <p role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          {ERRORS[error] ?? "Sign-in failed. Please try again."}
        </p>
      )}
      <a href={signIn} className={cn(buttonVariants({ size: "lg" }), "h-11 w-full")}>
        {refused ? "Try another account" : "Sign in with Google"}
      </a>
      {!refused && <p className="text-xs text-muted-foreground">Sign-in is by invitation.</p>}
      <PrivacyLink className="text-xs text-muted-foreground" />
    </main>
  );
}
