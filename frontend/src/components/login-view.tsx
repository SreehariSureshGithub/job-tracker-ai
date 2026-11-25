"use client";

import { useSearchParams } from "next/navigation";

import { buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { cn } from "@/lib/utils";

const ERRORS: Record<string, string> = {
  denied: "Sign-in was cancelled.",
  not_allowed: "That Google account is not allowed. Sign in with the owner account.",
  gmail_scope: "Gmail read access is required. Tick the Gmail permission on Google’s consent screen and try again.",
  state: "The sign-in session expired. Please try again.",
  exchange: "Google sign-in failed. Please try again.",
  no_refresh_token:
    "Google did not return a refresh token. Remove this app at myaccount.google.com/permissions, then sign in again.",
};

export function LoginView() {
  const error = useSearchParams().get("error");
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-6 px-4 py-8">
      <div>
        <h1 className="text-2xl font-semibold">Job Tracker AI</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Private job-search tracker. Signing in also grants read-only access to Gmail so replies can be matched to
          your applications.
        </p>
      </div>
      {error && (
        <p role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          {ERRORS[error] ?? "Sign-in failed. Please try again."}
        </p>
      )}
      <a href={`${API_URL}/auth/login`} className={cn(buttonVariants({ size: "lg" }), "w-full")}>
        Sign in with Google
      </a>
      <p className="text-xs text-muted-foreground">Only the owner’s Google account can sign in.</p>
    </main>
  );
}
