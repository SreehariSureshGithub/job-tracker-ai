"use client";

import { useEffect, useState } from "react";

type Application = {
  app_code: string;
  company: string;
  role: string;
  platform: string;
  status: string;
  date_applied: string;
};

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ok"; total: number; items: Application[] };

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Step 1 connectivity check only. The real Applications page arrives in step 2.
export default function Home() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    fetch(`${API_URL}/applications?limit=500`, { credentials: "include" })
      .then(async (res) => {
        if (!res.ok) {
          const body = await res.json().catch(() => ({}));
          throw new Error(body.detail ?? `HTTP ${res.status}`);
        }
        return res.json();
      })
      .then((data) => setState({ kind: "ok", total: data.total, items: data.items }))
      .catch((e: Error) => setState({ kind: "error", message: e.message }));
  }, []);

  return (
    <main className="mx-auto w-full max-w-5xl p-4 sm:p-8">
      <h1 className="text-2xl font-semibold">Job Tracker AI</h1>
      <p className="mt-1 text-sm text-zinc-500">Step 1: connectivity check</p>

      {state.kind === "loading" && <p className="mt-6">Loading…</p>}

      {state.kind === "error" && (
        <p className="mt-6 rounded border border-red-300 bg-red-50 p-3 text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200">
          Could not load applications: {state.message}
        </p>
      )}

      {state.kind === "ok" && (
        <>
          <p className="mt-6 font-medium">{state.total} applications in Supabase</p>
          <ul className="mt-3 divide-y divide-zinc-200 rounded border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
            {state.items.map((a) => (
              <li key={a.app_code} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 p-3 text-sm">
                <span className="font-mono text-zinc-500">{a.app_code}</span>
                <span className="font-medium">{a.company}</span>
                <span className="text-zinc-600 dark:text-zinc-400">{a.role}</span>
                <span className="ml-auto rounded bg-zinc-100 px-2 py-0.5 text-xs dark:bg-zinc-800">
                  {a.status}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </main>
  );
}
