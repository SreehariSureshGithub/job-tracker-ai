"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";
import { BellRing, ListChecks, MailSearch } from "lucide-react";

import { Logo } from "@/components/logo";
import { PrivacyLink } from "@/components/privacy-link";
import { buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { browserTimeZone } from "@/lib/format";
import { announceLogin } from "@/lib/session";
import { TAGLINE } from "@/lib/site";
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

const POINTS = [
  { icon: ListChecks, text: "See every application and where it stands." },
  { icon: MailSearch, text: "Connect Gmail if you like, and ApplTrack finds employers’ replies. It can only read your mail." },
  { icon: BellRing, text: "Know when it is time to follow up." },
];

/** The page around what is said: the logo above, the small print below. */
function Frame({ children }: { children: React.ReactNode }) {
  return (
    <main
      className="flex min-h-dvh flex-col items-center px-4 py-10"
      style={{
        backgroundImage: "radial-gradient(ellipse 90% 50% at 50% 0%, color-mix(in oklch, var(--primary) 9%, transparent), transparent 75%)",
      }}
    >
      <div className="my-auto grid w-full max-w-md gap-6">
        <Logo large className="justify-self-center" />
        <div className="surface grid min-w-0 gap-5 p-6 sm:p-8">{children}</div>
        <div className="flex flex-wrap items-center justify-center gap-x-2 text-xs text-muted-foreground">
          <span>by Sreehari Suresh</span>
          <span aria-hidden>·</span>
          <PrivacyLink />
        </div>
      </div>
    </main>
  );
}

/** Where a deleted account lands. */
function Deleted({ unconfirmed }: { unconfirmed: boolean }) {
  return (
    <Frame>
      <h1 className="text-2xl font-semibold tracking-tight">Your account is deleted</h1>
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
    </Frame>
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
    <Frame>
      <h1 className="text-xl font-semibold tracking-tight text-balance sm:text-2xl">{refused ? "This account can’t use this app yet" : TAGLINE}</h1>
      {refused ? (
        <p className="text-sm text-muted-foreground">Ask the person who shared the app with you to add your Google address. Then sign in again.</p>
      ) : (
        <ul className="grid gap-3 text-sm">
          {POINTS.map(({ icon: Icon, text }) => (
            <li key={text} className="flex items-start gap-3">
              <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-primary" />
              <span>{text}</span>
            </li>
          ))}
        </ul>
      )}
      {error && !refused && (
        <p role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          {ERRORS[error] ?? "Sign-in failed. Please try again."}
        </p>
      )}
      <div className="grid gap-3">
        <a href={signIn} className={cn(buttonVariants({ size: "lg" }), "h-11 w-full md:h-11")}>
          {refused ? "Try another account" : "Sign in with Google"}
        </a>
        {!refused && <p className="text-center text-xs text-muted-foreground">Sign-in is by invitation.</p>}
      </div>
    </Frame>
  );
}
