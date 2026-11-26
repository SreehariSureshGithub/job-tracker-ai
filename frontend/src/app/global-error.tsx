"use client"; // Error boundaries must be Client Components

import "./globals.css";

import { errorReference } from "@/components/error-view";

/** Last resort, when even the root layout failed: its own document, the OS colour scheme, no error details. */
export default function GlobalError({ error, retry }: { error: unknown; retry: () => void }) {
  const ref = errorReference(error);
  return (
    <html lang="en">
      <body className="min-h-dvh bg-background text-foreground antialiased">
        <title>Something went wrong · Job Tracker AI</title>
        <main className="mx-auto grid min-h-dvh w-full max-w-md content-center gap-4 px-4 text-center font-sans">
          <h1 className="text-2xl font-semibold tracking-tight">Something went wrong</h1>
          <p className="text-sm text-muted-foreground">The app couldn&apos;t load. Trying again usually works; your data is not affected.</p>
          <div className="flex justify-center gap-2 pt-2">
            <button type="button" onClick={() => retry()} className="min-h-11 rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground">
              Try again
            </button>
            {/* a full page load on purpose: the app itself failed, so client-side navigation can't be trusted */}
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
            <a href="/" className="inline-flex min-h-11 items-center rounded-md border px-4 text-sm font-medium">
              Reload the app
            </a>
          </div>
          {ref && <p className="text-xs text-muted-foreground">Reference: {ref}</p>}
        </main>
      </body>
    </html>
  );
}
