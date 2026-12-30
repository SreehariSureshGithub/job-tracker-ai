"use client";

import { Check, Database, Loader2, Package, Server, Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { buttonVariants } from "@/components/ui/button";
import { API_URL } from "@/lib/api";
import { hasPendingRequests, markBackendUp, onFirstApiResponse } from "@/lib/backend-status";
import { DEMO } from "@/lib/demo";
import { cn } from "@/lib/utils";
import { GITHUB_README_URL, WAKE_COPY } from "@/lib/wake-copy";

const SHOW_AFTER_MS = 1500; // a warm backend answers well before this: then the screen never appears
const POLL_MS = 2000;
const REQUEST_TIMEOUT_MS = 5000;
const SLOW_AFTER_MS = 90_000;
const TIP_EVERY_MS = 6000;
const NO_DATA_GRACE_MS = 1500; // a page that asks for no data (sign-in) does not wait for any

const STAGE_ICONS = [Server, Database, Package, Sparkles];

async function ping(path: string): Promise<Response | null> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), REQUEST_TIMEOUT_MS);
  try {
    return await fetch(`${API_URL}${path}`, { cache: "no-store", signal: ctl.signal });
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/**
 * Renders the app straight away and checks /health. If the backend has not answered within 1.5 s (a free-tier server
 * asleep), a full-screen loading screen covers the app until the backend, the database and the first data request
 * have really answered, then fades out. All its text is in lib/wake-copy.ts.
 */
export function WakeGate({ children }: { children: React.ReactNode }) {
  const copy = DEMO ? WAKE_COPY.demo : WAKE_COPY.real;
  const [visible, setVisible] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [gone, setGone] = useState(false);
  const [done, setDone] = useState(0); // stages finished: 0..4
  const [elapsed, setElapsed] = useState(0);
  const [tip, setTip] = useState(0);
  const shown = useRef(false);

  useEffect(() => {
    // The privacy page asks the backend for nothing, so it does not wake it either.
    if (window.location.pathname === "/privacy") return;
    let cancelled = false;
    const start = Date.now();
    const showTimer = setTimeout(() => {
      shown.current = true;
      setVisible(true);
    }, SHOW_AFTER_MS);
    const ticker = setInterval(() => setElapsed(Date.now() - start), 250);
    const tips = setInterval(() => setTip((t) => t + 1), TIP_EVERY_MS);
    const stop = () => {
      clearTimeout(showTimer);
      clearInterval(ticker);
      clearInterval(tips);
    };

    (async () => {
      // 1. The backend answers /health.
      for (;;) {
        const r = await ping("/health");
        await r?.text().catch(() => ""); // read the (tiny) body so the response is finished, not left open
        if (cancelled) return;
        if (r?.ok) break;
        await sleep(POLL_MS);
        if (cancelled) return;
      }
      markBackendUp();
      if (!shown.current) {
        stop(); // it was awake: the screen never appeared
        setGone(true);
        return;
      }
      setDone(1);
      // 2. The database answers /health/ready.
      for (;;) {
        const r = await ping("/health/ready");
        if (cancelled) return;
        const body = r ? await r.json().catch(() => null) : null;
        if (body?.db === true) break;
        await sleep(POLL_MS);
        if (cancelled) return;
      }
      setDone(2);
      // 3. The page's first data request answers (or the page asks for none).
      await new Promise<void>((resolve) => {
        const off = onFirstApiResponse(resolve);
        const check = () => {
          if (!hasPendingRequests()) {
            off();
            resolve();
          }
        };
        setTimeout(check, NO_DATA_GRACE_MS);
      });
      if (cancelled) return;
      setDone(3);
      await sleep(450);
      if (cancelled) return;
      setDone(4);
      await sleep(650);
      if (cancelled) return;
      stop();
      setLeaving(true);
      await sleep(reducedMotion() ? 0 : 450);
      if (!cancelled) setGone(true);
    })();

    return () => {
      cancelled = true;
      stop();
    };
  }, []);

  if (gone || !visible) return <>{children}</>;

  const eased = 85 * (1 - Math.exp(-elapsed / 20_000)); // creeps towards 85% while waiting
  const pct = Math.round(done === 4 ? 100 : Math.max(eased, [0, 88, 93, 97][done]));
  const slow = elapsed >= SLOW_AFTER_MS && done < 4;
  const seconds = Math.floor(elapsed / 1000);
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <>
      {/* The app keeps loading underneath, out of reach until the screen fades. */}
      <div className="contents" inert>
        {children}
      </div>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="wake-title"
        aria-describedby="wake-message"
        className={cn(
          "fixed inset-0 z-[100] overflow-y-auto bg-background transition-opacity duration-500",
          leaving && "pointer-events-none opacity-0",
        )}
        style={{
          backgroundImage:
            "radial-gradient(ellipse 80% 55% at 50% 0%, color-mix(in oklch, var(--primary) 16%, transparent), transparent 70%)," +
            "linear-gradient(color-mix(in oklch, var(--foreground) 4%, transparent) 1px, transparent 1px)," +
            "linear-gradient(90deg, color-mix(in oklch, var(--foreground) 4%, transparent) 1px, transparent 1px)",
          backgroundSize: "100% 100%, 28px 28px, 28px 28px",
        }}
      >
        <div className="mx-auto flex min-h-full w-full max-w-xl flex-col justify-center gap-6 px-4 py-10 md:py-16">
          <div className="flex items-center gap-3">
            <span className="relative grid size-11 shrink-0 place-items-center rounded-xl border bg-card shadow-sm">
              <Server className="size-5 text-primary" aria-hidden />
              {done < 4 && (
                <span className="absolute -right-1 -top-1 flex size-3">
                  <span className="absolute inline-flex size-full animate-ping rounded-full bg-amber-400 opacity-75 motion-reduce:animate-none" />
                  <span className="relative inline-flex size-3 rounded-full bg-amber-500" />
                </span>
              )}
            </span>
            <div className="grid min-w-0">
              <span className="font-mono text-[0.6875rem] font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                {done === 4 ? "Server online" : "Server waking"} · {clock}
              </span>
              <h1 id="wake-title" className="text-2xl font-semibold tracking-tight md:text-3xl">
                {copy.title}
              </h1>
            </div>
          </div>

          <p id="wake-message" className="text-[0.9375rem] leading-relaxed text-foreground/85">
            {copy.message}
          </p>

          <div className="grid gap-2">
            <div className="flex items-baseline justify-between font-mono text-xs font-semibold uppercase tracking-[0.18em]">
              <span className="text-muted-foreground">{done === 4 ? "Ready" : "Loading"}</span>
              <span className="tabular-nums text-foreground">{pct}%</span>
            </div>
            <div
              role="progressbar"
              aria-label="Waking up"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct}
              className="h-4 overflow-hidden rounded-full border-2 border-foreground/15 bg-muted p-0.5"
            >
              <div
                className="wake-stripes h-full rounded-full bg-primary transition-[width] duration-700 ease-out"
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>

          <ol className="surface grid gap-1 p-2" aria-live="polite">
            {copy.stages.map((label, i) => {
              const Icon = STAGE_ICONS[i];
              const state = i < done ? "done" : i === done ? "active" : "todo";
              return (
                <li
                  key={label}
                  className={cn(
                    "flex min-h-11 items-center gap-3 rounded-md px-2.5 text-sm transition-colors",
                    state === "active" && "bg-accent",
                    state === "todo" && "text-muted-foreground",
                  )}
                >
                  <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className={cn("flex-1", state === "done" && "font-medium")}>{label}</span>
                  {state === "done" ? (
                    <span className="grid size-5 place-items-center rounded-full bg-emerald-600 text-white dark:bg-emerald-500 dark:text-emerald-950">
                      <Check className="size-3.5" strokeWidth={3} aria-label="done" />
                    </span>
                  ) : state === "active" ? (
                    <Loader2 className="size-4 animate-spin text-primary motion-reduce:animate-none" aria-label="in progress" />
                  ) : (
                    <span className="size-4 rounded-full border-2 border-muted-foreground/30" aria-hidden />
                  )}
                </li>
              );
            })}
          </ol>

          {slow ? (
            <div role="alert" className="grid gap-3 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100">
              <div className="grid gap-1">
                <span className="font-semibold">{copy.slowTitle}</span>
                <span>{copy.slowMessage}</span>
              </div>
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => window.location.reload()} className={cn(buttonVariants(), "min-h-11 md:min-h-9")}>
                  {copy.retry}
                </button>
                <a href={GITHUB_README_URL} target="_blank" rel="noopener noreferrer" className={cn(buttonVariants({ variant: "outline" }), "min-h-11 bg-background md:min-h-9")}>
                  {copy.readme}
                </a>
              </div>
            </div>
          ) : (
            <p className="grid gap-1 text-sm" aria-live="off">
              <span className="font-mono text-[0.6875rem] font-semibold uppercase tracking-[0.2em] text-primary">{copy.tipLabel}</span>
              <span key={tip} className="wake-tip text-muted-foreground">
                {copy.tips[tip % copy.tips.length]}
              </span>
            </p>
          )}
        </div>
      </div>
    </>
  );
}
